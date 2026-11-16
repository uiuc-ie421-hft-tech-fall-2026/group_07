# Revision B review: grille and enclosure correction; support audit

This revision fixes the printable grille and enclosure visibility. It does **not** finish the support engineering. Earlier descriptions implying complete PSU/riser mounts were too strong.

- P01 now has 72 ventilation openings (18 columns by 4 rows), each 3.6 mm square on 4.8 mm pitch, leaving 1.2 mm ribs. The 56.25% open fraction applies to the repeating grid, not the whole fascia. The existing 7 mm fascia depth remains; airflow restriction is not tested.
- A side pull grip replaces the central grip covering the grille. Retention is still an M3 screw. This is inspired by perforated server carriers, not a replica of Supermicro's cam latch or lightpipe system.
- Both side skins, the lid and front skin appear by default in assembly_REVIEW.scad. Turn show_lid/show_side off for an intentional cutaway. The prior SCAD only provided one optional side skin.
- drawings/enclosed_review.png shows the enclosure; drawings/support_audit.png identifies the unfinished support arrangements. These are dimension-driven drawings, not photographs or exact-component renders.

## Audit findings requiring another mechanical revision

| Finding | Required correction |
|---|---|
| PSU guide angles are modeled, but upper restraints, latch catches and installed hard stops are absent | Design full metal cages tied to the frame with measured connector seating and withdrawal clearances; support the PSU cases without relying on connectors |
| S12 parts are flat blanks below approximate riser/card locations | Add vertical support brackets, metal standoffs, bracket-tail clamps and frame attachment details for all four assemblies |
| Motherboard hole array and backplane connector arrays are empty | Obtain dimensions/transfer templates before drilling; outline and hole placement cannot be inferred from board family |
| Motherboard tray is still a rectangular envelope occupying the PSU recess region | Trace and relieve the tray around actual motherboard/PSU interfaces |
| 1/8-inch under-tray reinforcement discussed but not modeled | Size bars and end connections against actual loads; a coplanar bar cannot simply overlap the angle flange without consuming extra thickness |
| Rear lower insert is a blank covering extraction/connector regions | Complete matched apertures and mounting interfaces; not a usable closed rear panel yet |
| Adapter feet and gussets are scheduled but not fully placed or drilled | Complete their geometry and fastener stack-ups before structural claims |
| Support checks are nominal envelopes only | Verify exact hardware collisions, loads, rail attachments, and populated thermal performance |

There is no established blanket requirement for a shelf. Conversely, the current model does not establish a shelf-free load rating. Old shelf-required statements elsewhere describe the superseded Revision A assumption; they are not a verified requirement.

Reference style: Supermicro MCP-220-00075-0B product page, https://store.supermicro.com/us_en/catalog/product/view/id/631 . Its documented LED lightpipes are not included in this printable design. No proprietary dimensions or factory fit are claimed.
