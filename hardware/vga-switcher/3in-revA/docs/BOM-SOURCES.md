# VGA switcher: component sourcing and scaling

Research date: 2026-10-29. This document records component choices and source evidence. Use the generated project BOM for exact assembled reference designators and quantities. Inventory and prices can change; figures below are planning allowances, not an order or quote.

## Core parts

| Function / references | 3-input quantity | Selected part | Package / fit | Evidence |
| --- | ---: | --- | --- | --- |
| Quad SPDT video switch | 4 | TI TS3V340DR, or tube-packaged TS3V340D | SOIC-16, narrow 3.9 mm body, 1.27 mm pitch; KiCad `Package_SO:SOIC-16_3.9x9.9mm_P1.27mm` | [TI datasheet](https://www.ti.com/lit/ds/symlink/ts3v340.pdf), [TI orderable part](https://www.ti.com/product/TS3V340/part-details/TS3V340DR) |
| VGA input/output receptacle | 4 | NorComp 180-015-213R001 | HD15 female, vertical through-hole, no integral mounting hardware; use checked local footprint | [NorComp drawing](https://content.norcomp.net/rohspdfs/Connectors/18Y/180/180-YYY-213RYY1.pdf), [DigiKey 180-15FE-ND](https://www.digikey.com/en/products/detail/norcomp-inc/180-015-213R001/858236) |
| Signal protection, D1-D28 | 28 | Nexperia PESD5V0F1BL-QYL | SOD882, bidirectional, 0.4 pF typical | [Nexperia datasheet](https://assets.nexperia.com/documents/data-sheet/PESD5V0F1BL-Q.pdf) |
| Local bypass capacitor, C1-C4 | 4 | Murata GRM21BR71C104KA01L, 100 nF 16 V X7R | 0805; one at each switch supply pin | See project BOM |
| Regulator capacitors, C5-C6 | 2 | Murata GRM21BR71C105KA01L, 1 uF 16 V X7R | 0805; regulator input/output | [AP2112 datasheet](https://www.diodes.com/datasheet/download/AP2112.pdf) |
| Input bulk capacitor, C7 | 1 | Murata GRM21BR61C106KE15L, 10 uF 16 V X5R | 0805 | See project BOM |
| Local regulator, U5 | 1 | Diodes Inc. AP2112K-3.3TRG1 | SOT-25 / SOT-23-5; 5 V input, 3.3 V output | [Manufacturer datasheet](https://www.diodes.com/datasheet/download/AP2112.pdf) |
| PTC fuse, F1 | 1 | Bourns MF-MSMF050-2 | 1812; 0.5 A hold, 1.0 ohm maximum R1 at 23 degrees C | [Bourns datasheet](https://www.bourns.com/docs/Product-Datasheets/mfmsmf.pdf) |
| 5 V header, J5 | 1 | JST B2B-XH-A(LF)(SN) | XH vertical, two positions, 2.50 mm pitch | [JST XH series](https://www.jst-mfg.com/product/index_sp.php?page=3&search_product=XH&type=1) |
| Pi control header, J6 | 1 | JST B6B-XH-A(LF)(SN) | XH vertical, six positions, 2.50 mm pitch | [JST XH series](https://www.jst-mfg.com/product/index_sp.php?page=3&search_product=XH&type=1) |
| Selector series resistors, R1-R2 | 2 | Yageo RC0805FR-071KL, 1 kohm 1% | 0805 | See project BOM |
| Enable series resistor, R3 | 1 | Yageo RC0805FR-07100RL, 100 ohms 1% | 0805 | See project BOM |
| Selector pulldowns, R4-R5 | 2 | Yageo RC0805FR-07100KL, 100 kohm 1% | 0805 | Deterministic selectors while disconnected |
| Enable-gate pulldown, R6 | 1 | Yageo RC0805FR-074K7L, 4.7 kohm 1% | 0805 | Defaults the enable transistor off, including against weak boot pullups |
| IC disable pullup, R7 | 1 | Yageo RC0805FR-0710KL, 10 kohm 1% | 0805 | Implements TI's recommended disabled startup state |
| Enable transistor, Q1 | 1 | Alpha & Omega Semiconductor AO3400A | SOT-23; G=1, S=2, D=3; characterized at 2.5 V gate drive | [AOS datasheet](https://www.aosmd.com/res/data_sheets/AO3400A.pdf) |
| Board mounting, H1-H4 | 4 mechanical features | M3 standoffs and suitable fasteners | 3.2 mm unplated holes | Choose for enclosure; no electrical component |
| VGA cables | 4 | Short, fully wired male-to-male VGA cables | Includes pin 9 / DDC pins when required | One per server and one to the converter |
| VGA-to-HDMI converter and Pi capture interface | 1 each | Separately selected and tested | Converter must be VGA **input** to HDMI **output**, independently powered, with required firmware timing support | Outside the switching PCB BOM |

The design manifest contains 55 electrical components and four mounting-hole features, for 59 placed items. For the external harness add one XHP-2 housing, one XHP-6 housing, and suitable JST XH crimp contacts (for example SXH-001T-P0.6 for its stated wire range). These mating cable parts are not PCB placements. Use a regulated 5 V +/-2% supply; keep the output pin-9 identification load within 50 mA. [JST XH drawing and contact selection](https://www.jst-mfg.com/product/pdf/eng/eXH.pdf)

The TS3V340D and TS3V340DR differ in shipping format; do not substitute its SSOP, TSSOP, TVSOP, or QFN variants into a SOIC board. [TI ordering information](https://www.ti.com/lit/ds/symlink/ts3v340.pdf)

The DigiKey NorComp page retrieved during research showed 696 units and USD 3.02 at quantity one. The switch is listed active by TI. A DigiKey TS3V340DR listing showed marketplace stock, while its ordinary reel option required 2,500 units; do not mistake that reel price for a one-board cut-tape price. [NorComp stock page](https://www.digikey.com/en/products/detail/norcomp-inc/180-015-213R001/858236), [TS3V340DR stock page](https://www.digikey.com/en/products/detail/texas-instruments/TS3V340DR/720870)

## Connector footprint verification

Start from `Connector_Dsub:DSUB-15-HD_Female_Vertical_P2.29x1.98mm_MountingHoles`, then use a local copy identified for NorComp 180-015-213R001. The official NorComp drawing, revision 29 sheet 2, gives:

| Feature | Manufacturer dimension | Generic KiCad geometry | Recommended local footprint |
| --- | --- | --- | --- |
| Along-row pitch | 0.090 in = 2.286 mm | 2.29 mm | Retain the checked rounded geometry |
| Row pitch | 0.078 in = 1.9812 mm | 1.98 mm | Retain the checked rounded geometry |
| Middle-row stagger | 0.045 in = 1.143 mm | 1.145 mm | Retain the checked rounded geometry |
| Mount-hole pitch | 0.984 in = 24.9936 mm | 25.00 mm | Retain the checked rounded geometry |
| Signal-hole suggestion | 0.043 in = 1.0922 mm | 1.00 mm drill | 1.10 mm finished drill, 1.6 mm pad |
| Mount-hole minimum | 0.126 in = 3.2004 mm | 3.20 mm drill | 3.25 mm finished drill, 4.3 mm pad |

The 00 hardware option is unthreaded; add compatible 4-40 jackscrew hardware if cable retention is needed. Check the actual ordered sample on a 1:1 print and account for washers, screw length, shell grounding, and cable hood clearance. A similar-looking solder-cup or right-angle HD15 is not a footprint substitute. [Manufacturer drawing](https://content.norcomp.net/rohspdfs/Connectors/18Y/180/180-YYY-213RYY1.pdf); [official KiCad footprint source](https://github.com/KiCad/kicad-footprints/blob/master/Connector_Dsub.pretty/DSUB-15-HD_Female_Vertical_P2.29x1.98mm_MountingHoles.kicad_mod)

## Scaling to 5 or 8 inputs

A binary tree has `N - 1` two-input nodes. Each seven-signal node needs two TS3V340 packages. Balanced trees keep the maximum number of switches in a path to `ceil(log2(N))`; five inputs should use a balanced tree rather than a four-stage chain.

| Inputs | Video-switch ICs | VGA receptacles | Maximum switch depth | Indicative PCB-parts allowance |
| ---: | ---: | ---: | ---: | ---: |
| 3 | 4 | 4 | 2 | USD 25-35 |
| 5 | 8 | 6 | 3 | USD 40-50 |
| 8 | 14 | 9 | 3 | USD 60-75 |

Allowances assume roughly USD 1.50-2.00 per switch, USD 3.02 per connector, and modest support parts. They exclude PCB fabrication/assembly, shipping, tax, cables, mechanical hardware, enclosure, Pi, converter, and capture device. The switch allowance is a budgeting assumption; obtain an actual low-quantity quote before buying. Connector area and cabling dominate physical size; three inputs are the most convenient first build. Adding optional independent EDID costs one programmed EEPROM, local decoupling, and DDC configuration parts per input, and requires a schematic revision.

## Considered alternatives

A relay tree is electrically possible but needs four DPDT relays per eight-wire node: 8 / 16 / 28 relays for 3 / 5 / 8 inputs. Omron G6K-2F-RF has specified RF characteristics, whereas ordinary G6K-2F-Y provides typical high-frequency curves. Relay coil power, flyback suppression, mechanical settling, and board area add work. [Omron G6K-RF datasheet](https://omronfs.omron.com/en_US/ecb/products/pdf/en-g6k_2f_rf.pdf)

For a future 5 V relay implementation, a low-drop logic-level MOSFET such as AO3400A avoids the coil-voltage loss of a ULN2003A Darlington driver. AO3400A has on-resistance specified at 2.5 V gate drive. Plain TPL7407L is not an unqualified 5 V replacement because its rated drive conditions use at least 8.5 V at COM. [AOS AO3400A](https://www.aosmd.com/res/data_sheets/AO3400A.pdf), [TI TPL7407L](https://www.ti.com/lit/ds/symlink/tpl7407l.pdf)

TS3V713EL integrates VGA functions but includes directional H/V buffers intended for a common source feeding one of two endpoints; reversing the entire device for multiple sources is inappropriate. Its QFN package is also less convenient for this prototype. [TI TS3V713EL datasheet](https://www.ti.com/lit/gpn/TS3V713EL)
