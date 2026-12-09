# Five-input VGA switcher: Illinois E-shop feasibility

Assessment date: 2026-10-30. This is a design assessment and constraint record, not a completed five-input PCB or a manufacturing release.

A five-input, one-output circuit is feasible using four two-input switching nodes, each containing two TS3V340 SOIC-16 devices. Eight ICs switch RGB, horizontal/vertical sync, and DDC SCL/SDA. A tree limits the longest path to three switching stages. This extends the existing circuit concept; the previous three-input layout cannot be scaled directly into a compliant milled board.

## Verified shop requirements

Source: [Illinois ECE in-house PCB prototyping guidelines](https://ece.illinois.edu/about/eshop/prototyping-guidelines), supplied by the user and checked on the assessment date.

| Constraint | Required treatment |
| --- | --- |
| One or two copper sides only | Use two layers; redistribute ground returns and signals without internal planes |
| No solder resist | Select accessible, hand-solderable packages; avoid narrow copper gaps and exposed copper beneath conductive component bodies |
| No silkscreen | Supply separate numbered assembly drawings; do not rely on printed PCB legends |
| No chemical through-hole plating | Every layer transition must have an explicit physical connection, normally a listed copper rivet |
| Maximum 50 rivets per board | Count all installed rivets, including any component-pin rivets and ground stitching; reserve margin below 50 |
| Minimum trace width 0.30 mm | Enforce in CAD, including neckdowns; use wider traces where feasible |
| Minimum copper spacing 0.30 mm | Enforce between different nets, including pads, traces, pours and rivet lands |

| Rivet internal diameter | External diameter | Required drilled hole | Minimum pad diameter |
| ---: | ---: | ---: | ---: |
| 0.60 mm | 0.80 mm | 0.90 mm | 1.40 mm |
| 0.80 mm | 1.00 mm | 1.10 mm | 1.70 mm |
| 1.00 mm | 1.40 mm | 1.50 mm | 2.50 mm |
| 1.20 mm | 1.60 mm | 1.70 mm | 2.70 mm |

The shop recommends the 1.00 mm internal-diameter rivet for through-hole components. The required drilled hole is therefore 1.50 mm, not 1.00 mm. Mechanical press access and clearance around the actual collars must also be checked. A drilled hole alone does not connect the two copper sides.

## Consequences for this design

The existing revision A is not shop-compatible: four copper layers, 96 small plated vias, and 0.16–0.25 mm traces. Its clean DRC report only verifies its original rules, not these new fabrication constraints.

The current HD15 connector footprint has approximately 2.29 mm pitch between neighboring signal pins. A 2.50 mm rivet land cannot be used on each such pin without overlap. Even smaller lands complicate routing and must fit the actual connector leads and rivet tooling. Six VGA connectors have 90 signal-position holes in total; riveting every position would exceed the limit before any routing or ground connections were counted.

Preferred starting architecture: panel-mounted VGA sockets connected with short, suitably shielded harnesses to accessible PCB solder lands or a deliberately selected connector footprint. Preserve the RGB shield/return connections and minimize exposed lead length. This avoids assuming that every VGA pin needs a rivet. A through-hole terminal connected on only its soldered side does not inherently need a rivet; a terminal used to join both sides does need a defined connection that can actually be assembled. Avoid inaccessible component-side solder joints beneath connector bodies.

Retain the 1.27 mm-pitch SOIC video switches, use generous passive footprints, and reconsider the tiny SOD882 protection devices for assembly without solder mask. Package substitutions require fresh capacitance, pinout and footprint verification. Keep analog paths short and ground copper as continuous as routing permits; assign a rivet budget to returns as well as signal crossings. Do not silently substitute wire jumpers or omit necessary ground connections to pass the rivet count.

RGB trace width must follow the selected board thickness, copper thickness, dielectric and return geometry. The 0.30 mm minimum does not establish 75-ohm impedance. Losing the close internal reference planes changes the analog design, so the old layout's impedance assumptions do not carry over.

The shop page does not specify board thickness, copper weight, dielectric properties or maximum usable dimensions. Those remain unresolved fabrication inputs. A final claim of compliance requires the completed routing, a counted rivet installation drawing, physical assembly review, and DRC under the shop rules. The 50-rivet limit is a design target here, not a demonstrated result.

## Acceptance for a completed revision

- Exactly five VGA inputs and one standard VGA output; no source +5 V rails tied together.
- Two copper layers, traces and clearances at least 0.30 mm, no hidden fine neckdowns.
- At most 50 installed rivets with the stated hole/land sizes, locations and assembly access documented.
- Ground and signal connectivity checked using actual rivet connections; unplated holes must not be treated as conductive barrels merely because CAD calls them through-hole pads.
- No reliance on solder mask or silkscreen; include assembly and rivet drawings, BOM and shop-compatible project files.
- Fresh electrical, connectivity and schematic-parity checks, followed by prototype testing on all five paths with the intended converter and firmware video modes.

Circuit evidence: [TI TS3V340 datasheet](https://www.ti.com/lit/ds/symlink/ts3v340.pdf). The architecture above is an engineering extension of the manufacturer's quad two-input switch, not a manufacturer-guaranteed five-input VGA system. EDID is still forwarded only to the selected source unless separately redesigned; select the source before server boot.
