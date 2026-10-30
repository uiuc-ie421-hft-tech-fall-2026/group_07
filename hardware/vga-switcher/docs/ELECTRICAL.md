# VGA 3-input / 1-output switch: electrical design notes

Status: prototype engineering design; no assembled-board signal-integrity, interoperability, or early-boot capture results are available yet. This board selects VGA. A separately powered VGA-to-HDMI converter and a compatible Raspberry Pi capture interface perform digitization and capture.

## Architecture

Four TI TS3V340D/DR quad SPDT video switches form a two-node tree. U1/U2 choose input 1 or input 2; U3/U4 choose that intermediate signal or input 3. Each node routes seven signals together: R, G, B, horizontal sync, vertical sync, DDC clock, and DDC data. The remaining channel is unused. No video source outputs are connected in parallel.

| IC | Channel A | Channel B | Channel C | Channel D |
| --- | --- | --- | --- | --- |
| U1, U3 | R | G | B | H sync |
| U2, U4 | V sync | DDC SCL | DDC SDA | Unused |

For the SOIC-16 package the switch pins are: IN=1, S1A=2, S2A=3, DA=4, S1B=5, S2B=6, DB=7, GND=8, DC=9, S2C=10, S1C=11, DD=12, S2D=13, S1D=14, /EN=15, VCC=16. Confirm the schematic and footprint against the exact package before assembly. [TI datasheet, pp. 1-2](https://www.ti.com/lit/ds/symlink/ts3v340.pdf)

The TS3V340 uses a 3.0-3.6 V supply and permits analog I/O from 0 to 5.5 V; its controls accept a high from 2 V. Powered-off isolation is specified with up to 5.5 V at an I/O. TI separately confirms that this device passes a 0-5 V signal with a 3.3 V supply. This supports both low-voltage RGB and 5 V VGA sync/DDC without applying VGA signals to Pi GPIO. [TI datasheet, pp. 5-6](https://www.ti.com/lit/ds/symlink/ts3v340.pdf); [TI SCDA012A, p. 21](https://www.ti.com/lit/an/scda012a/scda012a.pdf)

## VGA connections and power

| VGA pin | Function | Treatment |
| --- | --- | --- |
| 1, 2, 3 | R, G, B | Switched independently |
| 5, 6, 7, 8, 10 | Grounds / returns | Common board ground; short return paths |
| 9 at each source input | Source +5 V | Isolated from every other source and from local power; no baseline connection |
| 9 at output | Sink identification power | Local 5 V through F1; no blocking diode |
| 12, 15 | DDC SDA, SCL | Switched bidirectionally with the selected source |
| 13, 14 | H sync, V sync | Switched independently |
| 4, 11 | Legacy monitor identification | Unconnected in this DDC2 baseline |
| Shell | Cable shield | Bond to board ground / intended chassis connection |

J5 pin 1 accepts regulated **5 V +/-2%**; pin 2 is ground. F1 is a Bourns MF-MSMF050-2 PTC with 0.5 A hold rating. U5, an AP2112K-3.3TRG1, supplies local 3.3 V. C1-C4 provide 100 nF per video-switch IC; C5/C6 are 1 uF regulator input/output capacitors and C7 is 10 uF input bulk capacitance. There is no external 3.3 V input in this revision. Do not feed 5 V into VCC or a Pi GPIO. Output pin 9 has a **50 mA maximum design load budget** for identification power; power the converter separately. The PTC hold rating is not a precise current limit and does not enforce that 50 mA budget. [AP2112 datasheet](https://www.diodes.com/datasheet/download/AP2112.pdf); [Bourns MF-MSMF datasheet](https://www.bourns.com/docs/Product-Datasheets/mfmsmf.pdf)

J4 pin 9 connects directly to `5V_FUSED`; this revision has no reverse-current blocking at that pin. Use a VGA sink that does not drive power back into pin 9, and never cable J4 to a VGA source. F1 has 0.15 ohm minimum initial resistance and 1.0 ohm maximum one-hour post-trip resistance at 23 degrees C. With 4.90 V at J5, 50 mA identification load, and approximately 6 mA board load, the simple 1-ohm estimate gives 4.844 V before wiring/trace drop. Check delivered pin-9 voltage at minimum supply, full intended load, and expected temperature; the PTC resistance changes with temperature. Verify the converter's EDID remains available at that voltage. Do not connect any server's pin 9 to local power. [Bourns MF-MSMF datasheet](https://www.bourns.com/docs/Product-Datasheets/mfmsmf.pdf)

The baseline forwards DDC to the selected source. There are no extra DDC pullup resistors on the PCB; the source and converter must provide suitable DDC bias. Check this on the actual cable combination. Any later added pullup must reference the documented DDC rail and remain within the IC's 5.5 V I/O limit; it must never pull Pi GPIO to 5 V.

## Selection and startup

The common active-high disable, `OE_N` at the ICs' /EN pins, has a 10 kohm pullup to 3.3 V. Q1, an AOS AO3400A, pulls it low when the external **ENABLE is high**. Q1 has a 4.7 kohm gate pulldown and a 100 ohm series GPIO resistor. Thus a missing/unpowered controller leaves the video disconnected. Each selector has a 1 kohm series GPIO resistor and a 100 kohm pulldown. AO3400A has G=1, S=2, D=3 and on-resistance specified at a 2.5 V gate drive. [AOS datasheet](https://www.aosmd.com/res/data_sheets/AO3400A.pdf)

| J6 pin | Function |
| --- | --- |
| 1 | Ground |
| 2 | SEL_A, first-node selector |
| 3 | SEL_B, output-node selector |
| 4 | ENABLE, active high, 3.3 V GPIO |
| 5 | Ground |
| 6 | Unconnected |

J6 has no power output and is not a Pi 40-pin header. Wire its signals to three suitable GPIOs and common ground. In the table, S0 means SEL_A and S1 means SEL_B.

| J6 ENABLE | S1 | S0 | Output |
| --- | --- | --- | --- |
| 0 / floating | X | X | Disconnected |
| 1 | 0 | 0 | Input 1 |
| 1 | 0 | 1 | Input 2 |
| 1 | 1 | X | Input 3 |

Software must drive ENABLE low, wait 1 ms, change selectors, wait 1 ms, then drive ENABLE high. Those intervals allow for the transistor/pullup as well as the switch ICs; they do not represent converter relock time. Allow the actual converter/capture device time to lock after enabling. Avoid switching during a DDC transfer; a transfer interrupted by a switch can require a retry or reboot of a source that only reads EDID at startup. Initialize ENABLE low before configuring selectors.

The transistor prevents the local /EN pullup from directly feeding an unpowered Pi GPIO. It inverts the IC's disable logic, so do not drive J6 ENABLE using a software configuration that assumes active-low enable. This interface shares signal ground; it provides no galvanic isolation.

The strong gate pulldown holds Q1 off against a weak GPIO pullup, but a GPIO actively driven high during boot will enable the path. Choose an ENABLE GPIO with a suitable default low/pulldown state and configure it low first. Configure selectors only after disabling. Do not assume every Pi GPIO has the same boot behavior. At a 2.64 V GPIO high, the 100-ohm / 4.7-kohm divider gives approximately 2.585 V at the gate, above the MOSFET's 2.5 V characterized gate-drive point.

For early-boot capture, power the Pi, converter, and board first; select the intended server; wait for the capture path to be ready; then power on or reset that server. Keep it selected through the boot event of interest. Only one source is captured at a time.

## EDID and boot-time limitations

Unselected ports do not see the downstream EDID in the baseline. Some firmware reads EDID or checks for an analog load only during startup. Changing selection afterward does not guarantee that video starts. Always-on EDID would require a separate programmed EEPROM at each input and separation from the downstream DDC bus. A Microchip AT24C02C at address 0x50, with its write-protect asserted during operation, is a possible later DDC2 implementation. Each EEPROM should be powered from its own source's pin 9; do not join the source supplies. An unpowered legacy source pin 9 would require a separate, carefully isolated power solution. [Microchip AT24C02C datasheet](https://ww1.microchip.com/downloads/en/DeviceDoc/AT24C01C-AT24C02C-I2C-Compatible-Two-Wire-Serial-EEPROM-1Kbit-2Kbit-20006111A.pdf)

An EEPROM alone cannot guarantee analog monitor-load detection for every graphics controller. Permanent 75-ohm resistors on every input would also load the selected source in parallel with the converter and need a different buffered architecture. Do not add these resistors to the passive path.

Validate the converter and Pi capture interface directly on the actual server before attributing a problem to the switch. Legacy 720x400 at approximately 70 Hz, 640x480 modes, and firmware-specific modes need particular attention. A converter that accepts an operating-system desktop may still reject an earlier mode. EDID should advertise only modes supported by the complete path; it cannot force all firmware to use those modes. PiKVM also documents BIOS-only compatibility problems that can require an EDID change. [PiKVM troubleshooting](https://docs.pikvm.org/faq/#video-problems)

Physical VGA must already be emitting an image. If the server's BMC also implements its display controller, an external VGA capture path still depends on that display hardware being initialized; this board cannot expose a screen that has not been generated.

## Analog loss and layout

Inputs 1 and 2 traverse two switch ICs; input 3 traverses one. The nominal on-resistance is approximately 3 ohms per switch. For a conventional 75-ohm source and 75-ohm receiver, the additional DC amplitude ratio is `150 / (150 + added resistance)`.

| Path | Added resistance used in estimate | Relative amplitude | Additional loss |
| --- | --- | --- | --- |
| One switch, nominal | 3 ohms | 98.0% | 0.17 dB |
| Two switches, nominal | 6 ohms | 96.2% | 0.34 dB |
| Two switches, 6 ohms each | 12 ohms | 92.6% | 0.67 dB |

These are circuit estimates relative to a direct cable. The datasheet's 6-ohm maximum is specified at its stated test voltages/currents; the last row is an engineering allowance, not a guarantee for every RGB voltage or an assembled board. Its 500 MHz typical bandwidth is for one IC under its test conditions. Cascading, connector geometry, cable capacitance, and PCB routing change the result. [TI datasheet, pp. 6-7](https://www.ti.com/lit/ds/symlink/ts3v340.pdf)

The PCB is 150 x 132 mm, four layers, with top/bottom signal routing and inner ground planes. Use short RGB routes with continuous adjacent ground return, minimal layer transitions and no long branches. Target 75-ohm single-ended traces using the actual fabrication stackup rather than a guessed width. Keep clock/control and power currents away from RGB. Do not add a second 75-ohm shunt termination when the converter already provides one.

D1-D28, Nexperia PESD5V0F1BL-QYL devices, protect seven signal lines at each of four connectors. Their published typical capacitance is 0.4 pF and working voltage is 5.5 V. Their transient clamping voltage can exceed the TS3V340 absolute maximum, so low capacitance and component ESD ratings alone do not establish system protection. Board-level ESD testing is needed before assigning any complete-product immunity rating. [Nexperia PESD5V0F1BL-Q datasheet](https://assets.nexperia.com/documents/data-sheet/PESD5V0F1BL-Q.pdf)

Verify continuity and source-to-source isolation unpowered, confirm supply voltage before plugging in a server, then compare direct and switched captures on all three inputs at the same modes. Electrical-rule/design-rule checks verify CAD consistency, not picture quality or converter interoperability.
