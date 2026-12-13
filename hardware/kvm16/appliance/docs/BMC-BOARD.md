# BMC board

The BMC board is the controller's carrier. It turns the box's power input into rails, buffers every control line between the Pi and the VGA/USB selectors, and adds the management features of a small BMC: bus power monitoring, temperature, fan control, source detection and status LEDs. Video, Ethernet and USB stay on the Pi and on bought modules, so **the board has no high-speed signals**. It can be made on the shop's two-layer process: ≥0.30 mm copper, no mask or silkscreen, riveted vias, and at most 50 rivets.

Status: **Rev A draft layout**. The schematic, board and purchasing list are generated in [`../pcb/`](../pcb/README.md) from `pcb/design.json`. Nothing is fabrication-qualified yet: see the open items there.

## What connects to it

| Ref | Connector | To | Notes |
| --- | --- | --- | --- |
| J1 | 2×20 2.54 mm IDC box header | Pi 4B 40-pin header via ≤150 mm ribbon | Signals, plus 5 V on pins 2/4 (2.0 A limit, checked in `reports/checks.json`) |
| J2 | 2-pos 5.08 mm screw terminal | AUX DC panel jack | 10.8–14 V |
| J3 | 2-pos 5.08 mm screw terminal | PoE splitter 12 V output | |
| J4 | 2-pos 5.08 mm screw terminal | 2U switch rail converter | 12 V after F2 (3 A). Not fitted on 1U |
| J5 | 2-pos 2.54 mm | VGA→HDMI converter | 5 V. Cut a USB power lead, or use a USB-A power-only receptacle |
| J61–J65 | 2-pos 2.54 mm | VGA modules B1–B4, M1 at J6 | 5 V and GND, one per module. Matches `kvm16/vga-16in/control-power-wiring.csv` |
| J71–J75 | 5-pos 2.54 mm | VGA modules at J7 | GND, Sa, Sb, EN, GND. B1–B4 get S0/S1/EN_Bn; M1 gets S2/S3/EN_OUT |
| J8 | 9-pos 2.54 mm | USB selector J18 | GND, S0–S3, REQUEST, HOST_ABSENT, PI_3V3, GND. Same land order as the selector |
| J9 | 2-pos 2.54 mm | USB selector J19 | 5 V and GND |
| J10, J11 | 4-pin PC fan header | Fans 1 and 2 | Pins 1–4: GND, 12 V, tach, PWM |
| J12 | 4-pos 2.54 mm | I²C expansion | Pi 3V3, SDA, SCL, GND. For a future 16-channel ATX front-panel expander |
| J13 | 8-pos 2.54 mm | Front LEDs | PWR, AUX, PoE, ACT. Anode and cathode for each |
| J14 | 3-pos 2.54 mm | Debug UART | GND, TX, RX |

## Power path

1. **Inputs**: AUX (J2) and PoE 12 V (J3). Each has a TVS (SMBJ15A) and an **LM74700-Q1 ideal-diode controller** driving an N-MOSFET. Either source, or both, can feed the 12 V bus with no back-feed between them. The diode drop is about 20 mV instead of a Schottky's 0.45 V, which is worth about 1 W on the 2U.
2. **Bus**: F1 (5 A), then a 10 mΩ shunt read by the **INA219** (I²C 0x40). This gives the hub live volts, amps and watts for the whole box, and shows which source is carrying the load.
3. **5 V rail**: a **Pololu D36V50F5** module (5.5–50 V in, 5 V / 5.5 A out). The planned load is 2.27 A (`reports/checks.json`). It feeds the Pi through J1 and also feeds J5, J61–J65 and J9. Its pins (top view, components up) are on a 0.1 in grid along the left edge: 1/2 VOUT, 3–6 GND, 7/8 VIN, 9/10 VRP, 11 EN, 12 PG. EN, PG and VRP are left open.
4. **3.3 V**: an AP2112K-3.3 (SOT-23-5, 600 mA) from 5 V, for the buffers, LM75B and INA219 only. It replaces the LM1117 because it has no minimum-load or output-capacitor ESR requirement. It is never tied to the Pi's own 3.3 V.
5. **12 V branches**: the two fan headers, and (2U only) J4 through F2 to the switch's rail converter.

Source detection: AUX and PoE each go through a 47 kΩ/10 kΩ divider (2.1 V at 12 V, 2.8 V at 16 V) and a 1 kΩ series resistor, taken from *before* the ideal diodes. They read on BCM27 and BCM4. LED drivers for AUX and PoE come off the same nodes.

**Open power-sequencing issue.** HOST_ABSENT, fan tach and I²C use Pi-domain pull-ups. The AUX and PoE sense dividers run from the raw inputs through R4/R7 to J1 pins 13/7. Either can drive its GPIO while Pi 3.3 V is down. Qualify isolation for these two inputs before connecting the prototype to a Pi. Record off-state voltage and current with each source applied separately and during power-up and shutdown.

## Control buffers

Two **SN74LVC244A** octal buffers (SOIC-20) sit between the Pi and the selector harnesses. They protect the Pi's GPIO from long harness runs and absorb the S0/S1 fan-out to four banks plus the USB board.

| Buffer | Channels |
| --- | --- |
| U3 | S0, S1, S2, S3, EN_B1, EN_B2, EN_B3, EN_B4 |
| U4 | EN_OUT, USB_REQUEST, LED_ACT, 5 spare |

Each of the 11 Pi-side buffer **inputs** has a 100 kΩ pull-down (R12–R22), so the outputs are defined low while the Pi is off or unplugged. `/OE` is tied low and U4's five unused inputs are grounded. Before the Pi drives its pins, the boot-default pull-downs on BCM16/18/19/20/21/26 keep every enable and the USB request low. The VGA modules' own 4.7 kΩ enable pull-downs and the USB board's REQUEST gating then keep video and USB disconnected through boot. `tools/build.py` checks that every enable sits on a pull-down pin (BCM5–8 boot high).

## GPIO map (BCM)

Machine-readable in `design.json` → `gpio`, and checked against the Pi header pinout by `tools/build.py`.

| BCM | Pin | Net | Dir |
| --- | --- | --- | --- |
| 2 / 3 | 3 / 5 | I2C1 SDA / SCL | INA219, LM75B, J12 |
| 4 | 7 | POE_PRESENT | in |
| 5 / 6 | 29 / 31 | S0 / S1 | out |
| 23 / 24 | 16 / 18 | S2 / S3 | out |
| 16 / 18 / 19 / 26 | 36 / 12 / 35 / 37 | EN_B1–EN_B4 | out |
| 20 | 38 | EN_OUT | out |
| 21 | 40 | USB_REQUEST | out |
| 22 | 15 | USB_HOST_ABSENT (low = present) | in |
| 12 / 13 | 32 / 33 | FAN1_PWM / FAN2_PWM (hardware PWM0/PWM1, 25 kHz) | out |
| 25 / 8 | 22 / 24 | FAN1_TACH / FAN2_TACH | in |
| 27 | 13 | AUX_PRESENT | in |
| 7 | 26 | LED_ACT | out |
| 14 / 15 | 8 / 10 | UART TX / RX | J14 |
| 0 / 1 | 27 / 28 | reserved (HAT ID) | — |
| 17 | 11 | reserved (power-button GPIO in the kvm app config) | — |
| 9 / 10 / 11 | 21 / 19 / 23 | spare (SPI0) | — |

The USB selector shares the address bits through J8. See the [selector wiring guide](../../usb-16in/docs/WIRING.md#control-j18).

## Fans and sensors

- The fans are 4-pin PWM. A 2N7002 pulls each PWM pin to ground (open-drain, as Intel's 4-wire fan spec expects). Each tach input has a 10 kΩ pull-up to Pi 3V3 and 1 kΩ in series.
- LM75B (0x48) reads board air temperature, and the Pi's SoC temperature is a second sensor. The hub's existing adaptive fan-control logic (`bmc-fan-tuning`) can drive this box like a server BMC, with the same advise-only default.
- J12 brings I²C out for a future ATX front-panel expander: MCP23017s plus optocouplers to give power, reset and power-LED sensing for all 16 servers. It is reserved, not designed. Servers whose own BMC is on the switch already get power control over IPMI.

## Board outline and parts rules

- 120 × 100 mm, four M3 holes 4 mm in from each corner, mounted on 6 mm standoffs. Its allocated height is 28 mm, set by the D36V50F5 module and the IDC header.
- Packages: SOIC, SOT-23, SMB, 0805, 2512 and through-hole only. MSOP and other fine-pitch packages are out because of the 0.30 mm rule. The INA219 uses its SOIC-8 package (INA219AID) for the same reason.
- **Assembly convention**: through-hole bodies sit on top and their leads are soldered to lands on the bottom copper, because the shop does not plate holes. Every SMD part is on the bottom too, so **every land is on B.Cu**. F.Cu is a ground pour and the crossover layer; each F.Cu route costs two rivets.
- Route widths: the 12 V nets (AUX_IN, POE_IN, BUS12_RAW, BUS12_F, BUS12, SW12) 2.0 mm, 5 V 1.2 mm, GND 0.8 mm, signals 0.30 mm.
- U2 and U5 match the DBV top-view signal numbering on page 3 of the [TI LM74700-Q1 datasheet](https://www.ti.com/lit/ds/symlink/lm74700-q1.pdf). Check physical pin-1 orientation on the board print.

## Bring-up order

1. Board alone on a bench supply through J2. Check 5.0 V and 3.3 V, then load 5 V to 3 A.
2. Swap to PoE through the splitter. Apply both sources and pull each one in turn. The bus must not dip below the Pi's 4.63 V under-voltage threshold on the 5 V side. Read INA219 throughout.
3. Keep J1 disconnected while qualifying the AUX/PoE sense isolation with a fixture representing a Pi whose 3.3 V rail is off. Fit the Pi only after verifying the two sense inputs across power sequencing.
4. Connect one VGA module and the USB selector. Run the `kvm16/vga-16in` control sequence with the BCM numbers above.
