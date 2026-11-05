# Electrical review of the modular 16:1 adaptation

## Passive video path

The five-board tree contains 30 switch packages, but a selected channel traverses four switch elements: two on its input-bank PCB and two on M1. Unused banks are disabled. RGB, sync and DDC follow the same selection.

TI specifies 3-ohm typical on-resistance and 6-ohm maximum at the listed 1 V/2 V test points, and a 500 MHz typical single-device bandwidth under its specified load. Its 3.3 V-powered switch I/O allows 0–5.5 V. These are device/test-condition figures, not a guarantee for a four-device assembly. [TS3V340 datasheet, electrical and dynamic tables](https://www.ti.com/lit/ds/symlink/ts3v340.pdf).

An illustrative lumped DC calculation using a 75-ohm source and 75-ohm receiver gives relative amplitude `150/(150+4R)`. With R=3 ohms, this is 92.6%, or approximately 0.648 V from a nominal 0.700 V direct-connected level. With R=6 ohms it is 86.2%, approximately 0.603 V. The latter is a sensitivity calculation, not a guaranteed worst-case RGB result: the resistance table's test points do not cover every VGA signal level and condition. Cable and trace resistance, capacitance, receiver behavior and distributed reflections are excluded.

The added PCB path and internal cable are as important as DC loss. No video gain correction, output buffer or impedance matching redesign has been implemented. The 0.30 mm trace rule is a shop manufacturing constraint, not a demonstrated 75-ohm geometry. A future buffer would need appropriate source/load matching and gain; it cannot restore upstream bandwidth already lost. The [Analog Devices VGA switching note](https://www.analog.com/en/resources/design-notes/switching-vga-signals-in-a-notebook.html) explains source/load termination and the capacitance/edge-rate tradeoff.

Use only the final converter's intended RGB termination. Adding intermediate shunt loads would change the level much more than the switch resistance. Test two modules in cascade before committing five assemblies.

## DDC/EDID

The selected SDA/SCL path remains bidirectional. Four switch elements, two PCB routes, internal harness and external cables share one selected bus. Existing source and sink pullups can combine, while additional capacitance slows edges. No automatic extra pullups are specified: measure rise time and low level using the real endpoints. Pullup constraints depend on sink-current capability, bus voltage/capacitance and timing; see [NXP UM10204](https://www.nxp.com/docs/en/user-guide/UM10204.pdf).

No per-input EDID cache is present. Only the selected server can read the converter's EDID. For the requested BMC use, the baseline is selection before boot/reset, with no always-present monitor emulation. This is not a universal claim about server firmware: test cold boot, warm reset and later selection of a server that booted unselected. If reliable capture requires all sixteen to detect a monitor at once, add independent per-input EDID emulators with compatible contents. Do not join the sixteen DDC buses. That would require a distinct input daughterboard design. A server whose VGA controller is implemented by its BMC may produce no video before BMC initialization; an external switch cannot change that dependency.

## GPIO and supply loading

Each bank's SEL_A drives four switch control pins and SEL_B drives two. Four bank boards therefore present sixteen/eight control inputs to S0/S1, through four separate existing 1-kohm series resistors and 100-kohm pulldowns. The approximate pulldown current per shared selector is `4 × 3.3/101k = 0.131 mA`, plus input leakage. This is a slow control bus, not a pixel-clock interface.

Each enable input has 100 ohms in series with a gate and a 4.7-kohm pulldown. Separate enables draw approximately `3.3/4800 = 0.688 mA` each when high. Only the selected bank and M1 are enabled. Do not join their internal active-low OE_N nodes; each board has its own pullup/regulator domain. Verify actual GPIO high/low voltages and account for the host's other pin loads.

All boards use the same external 5 V supply at J6, but their 3.3 V regulator outputs stay separate. Only final output pin 9 is wired externally. Its 50 mA identification-power budget is not a precision current limit; the 0.5 A PTC does not enforce 50 mA. The design does not add reverse-current blocking at that output.

## Verification boundary

Module native checks establish PCB geometry and modeled copper connectivity. The system verifier uses those module pin assignments and the actual interconnect manifest to check all 32 enabled/disabled states and all 256 transitions. It also rejects swapped bank links, a cross-bank DDC short, a server pin-9 power tie, a local supply-to-ground short, joined regulator outputs and joined OE_N nodes. It does not simulate analog parasitics, establish an ESD rating, test real GPIO timing or qualify the rear panel.
