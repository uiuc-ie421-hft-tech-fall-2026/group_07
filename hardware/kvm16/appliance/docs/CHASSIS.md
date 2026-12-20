# 1U and 2U chassis

Both variants share one footprint, **440 mm wide × 590 mm deep**, and one lower deck: the five VGA modules, the USB selector, the Pi with its capture chain, and the BMC board. The 2U adds a rear upper shelf carrying a 16FE+2GE BMC switch, and moves power and network to the rear.

| | 1U | 2U |
| --- | --- | --- |
| Outer height | 43.7 mm (clear 42.1) | 88.1 mm (clear 86.5) |
| Rear panel | KVM/PoE + AUX DC stacked in one column, 16 VGA in one row at 24 mm pitch, USB lead entry | 16 VGA in 2 × 8, 16FE+2GE switch jack field, USB entry, AUX DC, KVM/PoE, vent |
| Front panel | 4 LEDs, VGA OUT, 2 × 40 mm fans | 4 LEDs, VGA OUT, 2 × 60 mm fans |
| BMC network | KVM port cabled to an **external** switch holding all server BMC ports | Switch **built in**: FE ports 1–16 take server BMCs directly |
| PoE needed | 802.3at (16.0 W at the PD) | 802.3bt Class 5 minimum (26.3 W at the PD; Class 6 planned) |
| Aux adapter | 12 V 2 A | 12 V 4 A |

Drawings (generated from `design.json` by `tools/build.py`):
- 1U: [front](../preview/1u-front-panel.svg), [rear](../preview/1u-rear-panel.svg), [floor](../preview/1u-floor.svg)
- 2U: [front](../preview/2u-front-panel.svg), [rear](../preview/2u-rear-panel.svg), [lower deck](../preview/2u-floor.svg), [upper deck](../preview/2u-upper-deck.svg)

They are allocation drawings. The cut files are generated from the same numbers (see Construction), but the connector and module sizes are still estimates: cut the fit coupon and measure before cutting sheets, the same rule as `kvm16/vga-16in/docs/MECHANICAL.md`.

### 1U rear packing

The 1U rear is full. The KVM/PoE keystone (bottom) and AUX DC jack (top) are stacked in a 16 mm column at the left, seen from outside. The 16 VGA sockets follow at 24 mm pitch, and the 24 mm USB lead entry sits at the right. Neighbouring plug envelopes are 2 mm apart, and the USB entry cut ends 0.4 mm inside the 6 mm side margin. Nothing more fits on the 1U rear: VGA OUT, the LEDs and the fans stay on the front. The only rear airflow is the gap between plugs, so side-wall slots replace the rear vent field.

## Construction (follows the 3U chassis's fabrication rules)

The sheet parts follow the rules the 3U chassis (`x10dru-3u-dual815/revC`, Rev C.1) uses for the user's OMAX 2652 waterjet. The rule values sit in `design.json` → `fab`, copied from `revC/params.py`:

- **Stock**: 1/32 in (0.79 mm) steel everywhere.
- **Folds**: no brake, so every fold is a perforated line. The slots are 1.5 × 6 mm with 4 mm bridges and 3 mm solid at each end; folds under 25 mm go in a vise. Bend allowance assumes r = t and K = 0.44.
- **Reliefs**: where a flange stops partway along an edge, a 1.5 mm relief is cut; where two flanges meet, the corner is notched.
- **Holes**: every mating hole is cut, so nothing is drilled at assembly. The flange side is slotted 0.8 mm across the fold (3.4 × 4.2 for M3, 4.5 × 5.3 for M4); the other side is round and sets the position.
- **Tab-and-slot**: 1.6 mm slots, snug on one face and alternating along the row.
- **Design checks**: holes ≥ 1.5 mm, ≥ 2 mm of metal between cuts, holes ≥ 2 mm from a fold, a relief at every fold end, and the machine envelope.
- **Nesting**: 12.7 mm sheet margin and ≥ 6 mm between parts. The cheapest stocked sheet combination is chosen from the same supplier quote as the 3U build.

`tools/build.py` generates every part from `design.json` (`tools/flats.py`), runs those rules on each flat as part of the normal checks, and nests the parts. Outputs:

| Path | Contents |
| --- | --- |
| `cut/waterjet/<1U\|2U>/SHEET_n_<size>.dxf` | **What goes to the OMAX**: whole nested sheets. Layers: `CUT_OUTSIDE`, `CUT_INSIDE`, plus `SHEET_EDGE` and `LABEL_NO_CUT` (turn those two off). No fold lines |
| `cut/waterjet/<variant>/<part>.dxf` | Single parts, for re-cuts |
| `cut/waterjet/FIT_COUPON.dxf` | **Cut this first**, from any offcut ≥ 210 × 100 mm. It has one of each panel cut-out (DE-15 vertical and horizontal, keystone, DC jack, LED), the M3/M4 round holes and flange slots, a tab slot and a perforated fold. Try the real connectors, screws and a fold on it before cutting panels |
| `cut/<variant>-sheet-nesting.svg` | Reference drawing with the fold lines (do not cut from it) |
| `cut/sheet_parts.csv`, `bend_table.csv`, `sheet_nesting.csv`, `waterjet_dfm.csv`, `fastening_schedule.csv` | Flat sizes, every fold with its clamp line, placements, design-rule findings (none) and every joint |

| Part | 1U | 2U | Folds |
| --- | --- | --- | --- |
| C01 | **One-piece tray**: floor plus both walls (523 × 590 flat) | **Floor pan** with 12 mm flanges up inside the skins. A one-piece tray would be 612 mm wide, wider than any stocked sheet, so it splits as the 3U floor does | 2 |
| C07 skins | — | Two flat side skins (590 × 87), no folds | 0 |
| C02 lid | Flat top with 12 mm returns that fold down outside the walls. The first 21 mm of each return is notched so it clears the ear legs; the waterjet vent slots are described below | same | 2 |
| C03 / C04 front and rear panels | Flat panel with 15 mm side flanges folded inward. Bottom tabs drop into floor slots | same; the rear flanges are split around the shelf | 2 |
| C06 shelf | — | Full-width plate with side flanges screwed to both walls, a 12 mm front lip, and 5 rear tabs locked in rear-panel slots between the VGA columns | 3 |
| C05 rack ears | **3/4 × 3/4 × 1/8 in angle**, 43 mm long (1U) or 87 mm (2U). Cut the 10 × 6.6 mm EIA slot in the ear leg: drill two 6.6 mm holes 3.4 mm apart and file between them | same | — |
| P01 | PETG comb that clamps the 16 USB leads one by one behind the entry | same | printed |
| P02 | PLA+ LED holders | same | printed |

**Sheet purchase** (cheapest stocked combination):
- **1U**: one 24×48 in sheet, $59.98.
- **2U**: two 24×36 in sheets, $73.96.

The stock counts are the 3U build's supplier quote: 3 × 24×36 and 2 × 24×48. The 3U alone uses three 24×36, so building it and a 2U needs a fresh quote.

**Fastening** (`cut/fastening_schedule.csv`; screws, the user's choice):
- **Screw count**: 18 on the 1U, 40 on the 2U.
- **J01, lid to walls**: M3 × 6 button heads into M3 U-clip (speed) nuts on the walls' top edges.
- **J03, rack ears and front panel**: the M4 bolts go through the ear leg (countersunk flush), the wall and the front panel's flange, with a nyloc inside. The front panel needs no screws of its own.
- **J02, J04, J05 (rear panel, 2U floor pan, 2U shelf)**: M3 × 6 button head outside, then a 7 mm washer and an M3 nut inside over the flange slot. Use blue threadlocker, as on the 3U.
- **T01 / T02, no fasteners**: the panels locate in the floor by tab-and-slot, and the 2U shelf in the rear panel.
- **Module mounting holes** in the floor are not cut yet, because the modules are not measured. Mark them from paper templates, as the 3U does for its motherboard, or add them to `design.json` once measured.

**Panels sit 3 mm in from the floor edge** (`panel_setback`), so the floor keeps 2.6 mm of metal outside the tab slots. The panel checks and plug envelopes allow for it.

**Same day**: dry the parts and wipe them with light oil. Waterjet-cut mild steel flash-rusts within hours. Micro-tab any part under 60 mm (only the fit coupon).

**DE-15 cut-outs** are a D (17.6 / 15.4 × 9.1 mm) with two 3.2 mm jackscrew holes at 24.99 mm. These are standard front-mount values, still estimates: confirm them on the fit coupon with the real Amphenol socket. That leaves 2.1 mm of metal between the D and each hole.

Ear check (in `tools/build.py`): the rack slot centre sits 12.55 mm out from the 440 mm body. The EIA slot is 10 mm wide horizontally (as on the 3U), so it spans 7.55–17.55 mm on the 19.05 mm leg. That leaves exactly the 1.5 mm minimum to the leg edge, with no margin: a narrower body or a 9.5 mm slot would add margin. With the angle heels the width over the ears is 446.4 mm, inside the 450 mm rail opening.

The 0.79 mm floor is not stiff over 438 × 588 mm on its own. Rely on the closed box (the lid and both panels screwed in place) and **support the rear of the chassis** on rails or a shelf. Ears-only mounting is not qualified. A 3/4 angle cross-member would need 19 mm of height that the 1U does not have under its modules.

## Rack width

`tools/build.py` checks the width at every section against EIA-310 (19 in panel 482.6 mm, rail opening 450 mm with 1 mm clearance per side):

| Section | Width | Limit |
| --- | --- | --- |
| Side walls | 440.00 | 448 |
| Over panel-flange screw heads (M3 button) | 443.30 | 448 |
| Over lid returns and their screw heads | 444.88 | 448 |
| Over the ear heel legs (M4 countersunk, flush) | 446.36 | 448 |
| Over the ear faces | 478.10 | 482.6 |

Every internal board, module and connector body also sits inside the 438.4 mm inner width, and every rear and front plug envelope stays inside the chassis outline. That leaves 1.8 mm of side clearance at the ears, so use countersunk ear screws: button heads there would add 2 × 2.2 mm and fail.

## Top-plate vents

The lid has fields of 2.5 × 40 mm slots on a 6 mm pitch, with 6 mm bridges ([1U](../preview/1u-lid.svg), [2U](../preview/2u-lid.svg)). The fields sit over the Pi and capture chain, the BMC board, the PoE splitter and the rear harness zone, and on the 2U also over the switch board. They stay 20 mm in from the side returns and 12 mm from the panel flanges. No field opens directly over the unmasked VGA or USB boards: 2.5 mm slots stop an M3 screw, but not a washer or wire clipping. On the 2U, the switch vent sits over B1/B2, but the solid shelf shields them. In a packed rack the unit above blocks these slots, so they only help with a gap above the box, or with the 2U where they mainly serve the fanless switch board.

## Lower deck (both variants)

Front to back (top view, x measured from the left wall as seen from the front):

- **Front zone, y 0–222 mm.** The USB selector (170 × 160) sits at the left, behind the VGA OUT socket and LEDs. In the middle is the Pi 4B, with the TC358743 board and the VGA→HDMI converter beside it, close to its CSI and USB-C ports. The BMC board is at the right, directly behind the fans.
- **Row B, y 236–381.** B4 and M1 are here. The third slot holds the PoE splitter (802.3at on the 1U, 802.3bt on the 2U), close to the rear KVM/PoE jack. On the 1U it leaves room for the future ATX front-panel expander.
- **Row A, y 391–536.** B1, B2 and B3.
- **Rear harness zone, y 536–588.** Socket bodies, coax bends and USB lead restraint.

On the 1U the USB lead entry is at the rear left (seen from the front), directly behind the USB selector's column, so the 16 leads run straight forward along the left wall. On the 2U the entry sits below the shelf, near the middle, and the leads cross over B2 to reach the left wall.

**The front zone is 222 mm deep only because the USB selector's provisional 170 × 160 mm outline does not fit a 135 × 145 mm module slot.** If the routed USB board fits that slot, it moves into row B beside the splitter. The 1U could then lose roughly 170 mm of depth. This is the biggest lever on chassis size.

## 2U upper deck

The shelf covers the rear right, seen from outside (the left half seen from the front), at z = 44 mm. That puts it above row A's modules (27.6 mm) and the lower row of VGA sockets (top at 37.7 mm). The switch board stands on 5 mm standoffs, with its RJ45 field centred 66 mm above the bottom, behind the current placeholder 194 × 30 mm window. Its top is at 79.8 mm, under the 85.5 mm lid limit. The upper row of VGA sockets sits beside the shelf, not over it.

The switch board's size (220 × 140 mm), the 194 × 30 mm rear window and the jack positions are placeholders until a real 16FE+2GE board is in hand. A likely layout is sixteen Fast-Ethernet jacks in two rows plus separate gigabit uplinks, not the old 2 × 12 ganged block; do not cut the rear panel from the placeholder. Prefer a non-PoE 12–48 V DC board. If a consumer board is used, measure the DC rail that its supply feeds the board, then size SW_DCDC to produce it from the 12 V bus.

## Airflow

The main controlled heat sources are in the front zone: Pi, capture chain, BMC buck and splitter. The VGA modules are passive; the 2U adds the fanless BMC switch target on the rear shelf. Fans at the front right push air over the BMC board and Pi. Air leaves through the rear vent field, the gaps between VGA sockets and side-wall slots behind the front zone. The 1U's rear is all connectors with no vent field, so plan side-wall slots at y ≈ 200–230 mm if a measured Pi temperature calls for it. Run the fans from J10/J11 under the hub's fan control, with the LM75B and the Pi SoC temperature as inputs.

## Checks before cutting metal

1. Measure every connector, plug and module and replace the allocations in `design.json`: the DE-15 hood at 22 × 38, the keystone with its patch plug at 48 mm deep, the DC jack, both splitters, the Pi capture chain and the switch board including its real jack positions. Rerun `python tools/build.py`.
2. Trial-fit two real VGA cables at 24 mm pitch (already open in `kvm16/vga-16in`). On the 2U, also check thumbscrew access between the two socket rows.
3. Fit the keystone patch: the right-angle internal plug has to clear row A at the rear on both variants, as the check assumes.
4. Measure the bundled USB lead entry for both variants.
5. Cut `cut/waterjet/FIT_COUPON.dxf` first. Measure the kerf and fold one coupon on its perforated line. If the flange lands more than 0.3 mm off, adjust `fab.k_factor`, as on the 3U.
6. Replace any connector dimensions the coupon disproves in `design.json`, rerun `python tools/build.py`, then cut the sheets.
