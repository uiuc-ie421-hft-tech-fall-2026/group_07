# Separate sixteen-server USB selector

This circuit connects a PoE-powered Raspberry Pi 4's USB device interface to one of sixteen servers. It carries the existing composite keyboard, mouse and virtual-media interface and selects the same numbered server as the VGA system. The sixteen fixed USB-A leads exit the rear of the chassis.

**Status: circuit prototype, not a manufacturing release.** The native schematic, component selection, electrical checks and preliminary separate-board placement are supplied. USB differential routing and the final stackup are not qualified. Do not fabricate an unrouted placement file or interpret a clean schematic ERC as a 480 Mbps performance test.

## Circuit

- U1–U15: fifteen Toshiba TC7USB40FT USB 2.0 switches form a balanced binary tree. Four switches lie in each selected D+/D− path. All share an active-low enable, pulled high at each device.
- Q1–Q16: independent high-impedance host-VBUS sensors. Each host powers only a 100 kΩ / 1 MΩ gate network; its power wire never feeds the Pi or local supply. Grounds remain common.
- U16/U17: a CD74HC4067 and Schmitt inverter select the matching host's presence signal.
- U18/U17/U20: hardware enables the data tree only when `REQUEST AND HOST_PRESENT` is true. The LVC buffer actively drives enable high and low to avoid a slow passive pull-up edge across fifteen switches.
- U20: an SN74LVC244A buffer protects the local logic supply from GPIO back-powering when the USB board is unpowered.
- Q18: open-drain host-status output, pulled up from the Pi's own 3.3 V domain.
- U19/F1: fused local 5 V input and 3.3 V regulator for this board. This is not a Pi power supply.

There is no independent watchdog in this revision. A controller frozen with REQUEST high can leave the currently selected powered host connected. Hardware absence detection still disconnects when that host loses VBUS. A precise VBUS undervoltage threshold is not implemented.

## Files

- `usb16.kicad_pro`, `usb16.kicad_sch` and child sheets: editable native circuit with project libraries.
- `usb16.kicad_pcb`: preliminary component placement, explicitly not a routed fabrication board.
- `design.json`: explicit part pin assignments; generators live in `tools/`.
- `bom.csv`, `placement.csv` and [purchasing notes](docs/PURCHASING.md).
- [Wiring and PoE power](docs/WIRING.md), [control plan](tools/control_sequence.py), [qualification and fabrication](docs/QUALIFICATION.md).
- `reports/circuit-checks.json`: all sixteen selections, both USB polarities, presence/request gating, independent VBUS domains, and injected faults. Analog behavior is outside this model.

The USB board adds space and wiring beyond the five VGA boards. The provisional 170 × 160 mm outline has not been fitted with the PoE HAT, Pi, capture converter or cable restraint in an actual 1U enclosure.

## Reproduce

```text
python tools/make_design.py
python tools/make_schematic.py
python tools/make_board.py
python tools/check_circuit.py
python tools/test_control_sequence.py
```

Retain the shop's two-layer limit, 0.30 mm minimum copper width/spacing, no mask/silk/plated component holes, and at most fifty rivets for the final routed board. Actual board thickness, copper and dielectric properties must be established before assigning USB pair widths. See the qualification checklist before ordering a batch.
