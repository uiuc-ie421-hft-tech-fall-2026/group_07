# Component purchasing

Use `bom.csv` for exact quantities and manufacturer numbers from the schematic. The PCB remains a placement draft; do not order a fabricated batch from it. Bare components can support a small electrical prototype before the full routing is approved.

The dedicated USB switch is **TC7USB40FT(EL)**, Mouser **757-TC7USB40FTEL**. The reviewed [Mouser listing](https://www.mouser.com/ProductDetail/Toshiba/TC7USB40FTEL?qs=kCoibBsLrzajtKNhfcyKxw%3D%3D) showed stock during the2026-11-05 review; availability and pricing must be rechecked at checkout. Fifteen are required. Do not substitute a different TSSOP USB switch by package name alone.

Other key orderable components are **CD74HC4067M96** (wide SOIC24, not HCT/SSOP/TSSOP), **SN74HC14DR**, **SN74HC08DR**, **SN74LVC244ADWR** (wide SOIC20), **AP2112K-3.3TRG1**, **DMN2056U-7**, and **MF-MSMF050-2**. Resistors and capacitors use0805 lands; exact values and orderable numbers are in the BOM. The17 MOSFETs comprise16 sense devices and one open-drain status driver.

Additional assembly materials, not fitted ICs: sixteen shielded USB2.0 leads with USB-A male server ends, one short USB2.0 A-to-C cable modified as the Pi-only data harness, nine control/power-sense wires at J18, a local5V/GND feed at J19, individual cable restraints, rear cable-entry protection and four board supports. Cable lengths and entry hardware remain to be selected from the actual enclosure. No host-USB receptacles are required on this PCB. Final rivet quantity awaits routing.
