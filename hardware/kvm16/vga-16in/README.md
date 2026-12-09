# 16-input VGA switcher — modular prototype

**Sixteen panel-mounted VGA inputs, one VGA output, five identical 4:1 PCBs.** Four input banks feed a fifth selector. This adapts the routed no-ESD board without making a large single PCB that exceeds the shop's rivet limit. Fabricate **five copies** of [the module PCB](../../vga-switcher/4in-no-esd/vga4.kicad_pcb); the module's own schematic and assembly files apply to each copy.

This is an electrical/interconnect prototype using checked PCB geometry, **not a qualified 16-input video product or a chassis fabrication release**. The target is a **dedicated 1U chassis**, with 2U as the fallback. The current BMC workflow selects one server before boot/reset and forwards EDID only to it; actual server behavior still needs testing. It contains no external ESD clamps. **The complete KVM now also requires sixteen rear captive USB leads for keyboard/mouse and virtual media. USB switching hardware is not yet implemented; the checked five-board design remains the VGA subsystem.**

## Architecture and files

![System overview](preview/system-overview.svg)

| Module | Its four input connections | Its output |
| --- | --- | --- |
| B1 | Rear inputs 1–4 at J1–J4 | J5 → M1.J1 |
| B2 | Rear inputs 5–8 at J1–J4 | J5 → M1.J2 |
| B3 | Rear inputs 9–12 at J1–J4 | J5 → M1.J3 |
| B4 | Rear inputs 13–16 at J1–J4 | J5 → M1.J4 |
| M1 | B1–B4 outputs | J5 → external VGA converter/capture |

The panel sockets are **Amphenol L77HDE15S**, Mouser **523-L77HDE15S**, mounted mechanically to the panel and wired to solder lands. No extra sockets are required on the four internal links. A passive connector daughterboard is optional future work; it is not part of the checked design. The selected parts are solder-cup connectors, so do not insert them into an unverified PCB footprint.

- [KVM16 BMC appliance](../appliance/README.md): controller (Pi 4B + BMC board), aux/PoE power and the 1U / 2U (built-in BMC switch) chassis for this VGA tree and the USB selector.
- [USB integration requirements](docs/USB-INTEGRATION.md) and [provisional USB allowances](usb-provisional-allowances.csv): sixteen fixed USB-A leads, a rear cable entry and a separate USB selector still to be designed. These allowances are not an order-ready BOM.
- [VGA system BOM](system-bom.csv): 5 PCBs, 125 fitted SMD components, 245 rivets and **17 external sockets**, plus harness/hardware allowances. Do not multiply the module BOM's five-socket allowance by five.
- [Point-to-point harness wiring](harness-wiring.csv): all 16 inputs, four internal links and the output.
- [Control/power distribution](control-power-wiring.csv) and [selection table](selection-table.csv): signal names, module terminals and all 16 input codes.
- [Harness and assembly instructions](docs/ASSEMBLY.md): pin-9 isolation, coax returns, power and bring-up.
- [Electrical review](docs/ELECTRICAL-REVIEW.md): four-stage loss estimate and limits, DDC/EDID and control loading.
- [1U rear-panel concept](preview/rear-panel-concept.svg), [2U fallback](preview/rear-panel-2u.svg), [PCB envelope](preview/pcb-envelope.svg), and [mechanical requirements](docs/MECHANICAL.md): provisional packaging drawings, not drilling/cutting templates.
- [System verification](reports/system-checks.json): 32 enabled/disabled selection states, 224 signal cases, all 256 transitions, and six injected assembly mistakes.
- `system.json`: machine-readable module instances and wiring; `tools/` reproduces and checks the system package.

## PCB and chassis requirements

Each 135 × 145 mm PCB retains two layers, ≥0.30 mm tracks/clearance, 0.40 mm ground-pour clearance, **49 rivets**, no wire jumpers, no mask/silkscreen and no chemically plated holes. Inter-board harnesses are chassis wiring, not PCB crossover jumpers. Each board needs all its specified rivets installed and soldered on both faces. Board thickness and rivet length remain subject to shop confirmation.

The five modules are rotated 90 degrees and arranged in two columns over three rows, occupying a **300 × 425 mm board-only bounding envelope** with 10 mm gaps. Reserve at least **330 × 500 mm of unobstructed internal floor** for the illustrated boards and wiring allowances. This is an allocation, not a confirmed enclosure size: connector backs, actual coax bend radii, supports and the Pi/capture hardware must still be checked. The sixth board position is unallocated space, not a verified USB selector/Pi/capture fit. The USB subsystem adds an unresolved internal-space requirement.

The 1U concept uses **one row of 16 vertically oriented sockets at 24 mm pitch**, within an illustrative 415 × 43.7 mm panel region. It assumes each rotated cable hood and screws fit inside 22 × 38 mm; this is an acceptance envelope, not a measured or sourced cable specification. A 24 × 32 mm region at the right is reserved for the sixteen captive USB leads. Check the actual cable bundle, entry hardware, access and adjacent rack equipment. If the real plugs cannot fit, use the retained 2U two-row arrangement. The single VGA output can sit on the front. Drawings omit fabrication cutouts; select the enclosure and measure the mating cables before machining.

## Control

Nine **3.3 V GPIO outputs** are used: S0/S1 shared by four banks, S2/S3 for M1, EN_B1…EN_B4, and EN_OUT. Physical Pi pin assignments are deliberately not chosen without checking the host's other GPIO uses. Connect at each board's J7; do not join internal OE_N or the separate regulator outputs.

For input `n` from 1 to 16, encode `n−1` in S3…S0. Enable only bank `1 + floor((n−1)/4)` and M1. Disable M1 first, disable all banks, wait 1 ms, set the four selector bits, wait 1 ms, enable the selected bank, wait 1 ms, then enable M1 and wait for the capture chain to relock. Initialize all enable GPIOs low. The pure-Python [control sequence](tools/control_sequence.py) supplies ordered operations but does not touch real GPIOs or integrate with the server application.

## Qualification before ordering five assemblies

**Bench-test two 4:1 boards in series first.** The selected path crosses four switch elements, so the original single-board bandwidth cannot be assumed. Compare direct versus cascaded firmware/text modes using the actual cables and capture converter; check RGB levels/edges, sync locking and EDID repeatedly. Establish the supported upper video mode by measurement. No extra 75-ohm termination belongs on an internal link.

Only the selected server sees the converter's EDID. The baseline BMC workflow is to select a server before its boot/reset; qualify cold boot, warm reset and switching to an already-running unselected server on the actual hardware. If that server suppresses VGA without an attached monitor, per-input EDID emulation may be needed and is **not implemented**. The switch can capture only VGA that the server actually produces; it cannot produce pre-BMC video when VGA initialization itself depends on the BMC.

## Reproduce

```text
python tools/build_system.py
python tools/verify_system.py
python tools/render_system.py
```

The verifier checks the module PCB/design hashes and its recorded native validation before evaluating the interconnect. If the module changes, revalidate it and rebuild this package. The existing module PCB passes native KiCad ERC/DRC, schematic parity and copper connectivity checks; system tests cover VGA only and are an ideal wiring/control model and do not establish analog performance or mechanical fit. Prices/stock are not refreshed by these generators.
