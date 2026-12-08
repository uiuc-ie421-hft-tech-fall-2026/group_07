# 1U and 2U chassis

Both variants share one footprint, **440 mm wide × 590 mm deep**, and one lower deck: the five VGA modules, the USB selector, the Pi with its capture chain, and the BMC board. The 2U adds a rear upper shelf carrying a 24-port switch, and moves power and network to the rear.

| | 1U | 2U |
| --- | --- | --- |
| Outer height | 43.7 mm (clear 42.1) | 88.1 mm (clear 86.5) |
| Rear panel | KVM/PoE + AUX DC stacked in one column, 16 VGA in one row at 24 mm pitch, USB lead entry | 16 VGA in 2 × 8, 24-port switch jack block, USB entry, AUX DC, KVM/PoE, vent |
| Front panel | 4 LEDs, VGA OUT, 2 × 40 mm fans | 4 LEDs, VGA OUT, 2 × 60 mm fans |
| BMC network | KVM port cabled to an **external** switch holding all server BMC ports | Switch **built in**: ports 1–16 take server BMCs directly |
| PoE needed | 802.3at (16.0 W at the PD) | 802.3bt Class 5+ (34.2 W at the PD) |
| Aux adapter | 12 V 2 A | 12 V 4 A |

Drawings (generated from `design.json` by `tools/build.py`):
- 1U: [front](../preview/1u-front-panel.svg), [rear](../preview/1u-rear-panel.svg), [floor](../preview/1u-floor.svg)
- 2U: [front](../preview/2u-front-panel.svg), [rear](../preview/2u-rear-panel.svg), [lower deck](../preview/2u-floor.svg), [upper deck](../preview/2u-upper-deck.svg)

They are allocation drawings, **not cutting templates**. Panel cut-outs get frozen into DXF only after the connectors, plugs and modules have been measured. That follows the same rule as `vga-switcher-16in/docs/MECHANICAL.md`.

### 1U rear packing

The 1U rear is full. The KVM/PoE keystone (bottom) and AUX DC jack (top) are stacked in a 16 mm column at the left, seen from outside. The 16 VGA sockets follow at 24 mm pitch, and the 24 mm USB lead entry sits at the right. Neighbouring plug envelopes are 2 mm apart, and the USB entry cut ends 0.4 mm inside the 6 mm side margin. Nothing more fits on the 1U rear: VGA OUT, the LEDs and the fans stay on the front. The only rear airflow is the gap between plugs, so side-wall slots replace the rear vent field.

## Construction (matched to the shop)

All sheet parts are 1/32 in (0.79 mm) steel, waterjet cut, with perforated fold lines. Each part has at most two folds. Screws join the parts, and tab-and-slot locates them where it can.

| Part | Description | Folds |
| --- | --- | --- |
| C01 tray | Floor plus both side walls. The side-wall top edges carry tabs for U-clip (speed) nuts, and the floor has locating slots for the panel tabs and module standoffs. | 2 |
| C02 lid | A flat sheet whose two side returns fold down outside the walls, notched for the first 21 mm so they clear the ear legs. M3 button heads go into the speed nuts. Waterjet vent slots: see below. | 2 |
| C03 / C04 front and rear panels | A flat panel with two side flanges, screwed to the walls. Bottom tabs drop into floor slots. Every port, grille and vent field is waterjet cut. | 2 |
| C05 rack ears | **3/4 × 3/4 × 1/8 in angle**, 43 mm long (1U) or 87 mm (2U). One leg bolts to the side wall with 2 or 3 M4 screws and nylocs; the other leg is the ear. | — |
| C06 shelf (2U) | A flat plate with two side flanges screwed to the walls. The rear panel's top flange carries its back edge. | 2 |
| P01 | PETG comb that clamps the 16 USB leads one by one behind the entry | printed |
| P02 | PLA+ LED holders | printed |

Ear check (in `tools/build.py`): the rack slot centre sits 12.55 mm out from the 440 mm body, so the 6.5 mm slot spans 9.3–15.8 mm on a 19.05 mm leg. With the angle heels the width over the ears is 446.4 mm, inside the 450 mm rail opening.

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

The shelf covers the rear right, seen from outside (the left half seen from the front), at z = 44 mm. That puts it above row A's modules (27.6 mm) and the lower row of VGA sockets (top at 37.7 mm). The switch board stands on 5 mm standoffs, with its 2 × 12 ganged jacks centred 66 mm above the bottom, behind a 194 × 30 mm window. Its top is at 79.8 mm, under the 85.5 mm lid limit. The upper row of VGA sockets sits beside the shelf, not over it.

The switch board's size (220 × 140 mm) and its jack block are placeholders until a real board is in hand. Most 24-port desktop switches run from an internal AC supply. Measure the DC rail that supply feeds the board, then size SW_DCDC to produce it from the 12 V bus. A 12–48 V industrial board avoids the converter but costs more.

## Airflow

The heat sources are all in the front zone: Pi, capture chain, BMC buck and splitter. The VGA modules are passive. Fans at the front right push air over the BMC board and Pi. Air leaves through the rear vent field, the gaps between VGA sockets and side-wall slots behind the front zone. The 1U's rear is all connectors with no vent field, so plan side-wall slots at y ≈ 200–230 mm if a measured Pi temperature calls for it. Run the fans from J10/J11 under the hub's fan control, with the LM75B and the Pi SoC temperature as inputs.

## Checks before cutting metal

1. Measure every connector, plug and module and replace the allocations in `design.json`: the DE-15 hood at 22 × 38, the keystone with its patch plug at 48 mm deep, the DC jack, both splitters, the Pi capture chain and the switch board. Rerun `python tools/build.py`.
2. Trial-fit two real VGA cables at 24 mm pitch (already open in `vga-switcher-16in`). On the 2U, also check thumbscrew access between the two socket rows.
3. Fit the keystone patch: the right-angle internal plug has to clear row A at the rear on both variants, as the check assumes.
4. Measure the bundled USB lead entry for both variants.
5. Freeze panel cut-outs and emit DXFs from the same numbers, following the 3U chassis's sheet-part generator conventions (`x10dru-3u-dual815/revC`).
