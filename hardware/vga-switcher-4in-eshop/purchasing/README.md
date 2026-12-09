# Four-input VGA switcher purchasing list

Prepared for **one prototype of board revision `0ab851e`**, using US/USD distributor listings accessed October 30–31, 2026. These are retrieved web snapshots, some from indexed pages, not reserved stock or checkout quotes.

- [Editable purchasing workbook](outputs/01a188f1/vga4-purchasing.xlsx): required quantities, suggested order quantities, spares, prices, supplier SKUs, product links, packaging and sourcing notes. The second sheet lists assembly materials still to specify.
- [Purchasing CSV](purchasing-bom.csv): the 14 component/socket purchasing lines, suitable for filtering or adapting to a distributor BOM-upload format. It includes unresolved and backordered items; it is not an order-ready cart.
- [Source snapshot data](source-data.json): recorded inputs for this purchasing revision.

The **priced-line subtotal is $46.98**, including spares and backorder prices. It covers 12 of the 14 component/socket lines. It **excludes the video-switch ICs and exact 100 nF capacitor MPN**, plus PCB fabrication, rivets, harness wiring/coax, mounting hardware, enclosure, external system equipment, shipping, tax and tariffs. This is not the total cost of a complete working switcher. Changing order quantity may change the vendor's unit-price tier; update both fields in the workbook.

The board needs 60 fitted SMD components and five panel sockets. Suggested spares include two switch ICs, 15 tiny ESD diodes, one panel socket and small quantities of passives, regulator, MOSFET and fuse. The 48 installed rivets are listed separately. J1–J5 harness assembly placeholders are not additional purchases on top of the five sockets. J6/J7 are PCB wire lands, not pin headers.

## Sourcing issues to resolve before ordering

| References | Issue | Purchasing action |
| --- | --- | --- |
| U1–U6 | **TS3V340DR**, narrow SOIC-16, is the required package. DigiKey's standard offer is a 2,500-piece reel. Mouser's European listing shows individual cut tape, but a US price was not verified. | Request an 8-piece cut-tape quote from Mouser. [Mouser listing](https://eu.mouser.com/en/ProductDetail/Texas-Instruments/TS3V340DR?qs=sGAEpiMZZMvjbjwkTuU2aWJBRCKmoVoewYhj%252By7I4cE%3D). Do not buy TSSOP, SSOP, TVSOP or QFN variants for this PCB. |
| D1–D35 | **PESD5V0F1BL-QYL** is backordered at Mouser. The indexed page quotes $0.394 each at 10–99 pieces and lists December 2026 receipts. | Confirm a ship date for 50 pieces. [Mouser exact part](https://www.mouser.com/en/ProductDetail/Nexperia/PESD5V0F1BL-QYL?qs=vvQtp7zwQdOjMH40EhP7JA%3D%3D). A substitute needs electrical and land-pattern review, especially capacitance; no ESD substitute is approved here. |
| C1–C6 | An authorized small-quantity source for the exact **GRM21BR71C104KA01L** was not verified. | Proposed substitute: **KEMET C0805C104K5RACTU**, 100 nF ±10%, X7R, 50 V, 0805. [DigiKey 399-C0805C104K5RACTUCT-ND](https://www.digikey.com/en/products/detail/kemet/C0805C104K5RACTU/411169), $0.100 each at 10 pieces ($1.00), stock listed. It matches the BOM value/dielectric and nominal 0805 size with a higher voltage rating. Record the substitution in the assembly BOM before use. It is excluded from the $46.98 subtotal. |
| C7,C8 | The exact DigiKey product snapshot lists stock, but another listing disagrees. | Confirm stock for **GRM21BR71C105KA01L**, SKU **490-1691-1-ND**, before ordering. |
| C9 | **GRM21BR61C106KE15L** is shown with zero stock. The listed incoming date has passed. | Obtain a current ship date or review a 10 µF, 16 V or higher, X5R/X7R, 0805 replacement with adequate effective capacitance at 5 V. No replacement is selected in the order list. |
| F1 | **MF-MSMF050-2** has stock listed but is marked not recommended for new designs. | The specified part can serve this prototype. Review a successor before a production revision; this purchasing update does not change the circuit. |

TI identifies **TS3V340D** (tube) and **TS3V340DR** (reel) as the same device with different carriers. The tube variant is a package-compatible sourcing alternative, but its US stock and small-quantity price remain unverified. [TI carrier/package information](https://www.ti.com/product/TS3V340/part-details/TS3V340D).

## Panel sockets and assembly materials

Use five **NorComp 180-015-203L001** female, three-row HD15 solder-cup panel sockets; six are budgeted to allow one spare. [Mouser 636-180-015-203L001](https://www.mouser.com/en/ProductDetail/NorComp/180-015-203L001?qs=%2Fuobf7CwY0kJ7mnPbWlKpQ%3D%3D) lists $3.44 each at 1–9 pieces in the retrieved US snapshot. [DigiKey T815FE-ND](https://www.digikey.com/en/products/detail/norcomp-inc/180-015-203L001/858232) is an alternate exact-part source, with price to confirm. Mounting/jackpost hardware is separate. See [harness instructions](../docs/HARNESS.md) for the drawing and pin mapping.

The remaining material quantities are 48 shop-supplied EasyContac rivets, 15 short 75 Ω coax sections, five socket mounting/jackpost sets (10 jackposts total), five independent harness strain-relief sets, four PCB mounting sets, and a signal/control/power wire and insulation allowance. Confirm rivet length only after the shop confirms board thickness. Select coax cut lengths and panel hardware after the enclosure layout is known. Do not buy a generic PCB-mounted or ordinary two-row 15-pin D-sub in place of the specified socket.

The original [engineering BOM](../bom.csv), circuit and PCB are unchanged. Purchase cut tape for small SMD quantities to avoid custom-reel fees. No items have been ordered.

## Verification

The purchasing list reconciles to all 13 SMD BOM groups (60 fitted components) and the five panel sockets. Workbook line costs and the partial subtotal were recalculated and checked against an independent sum, including an order-quantity change. The workbook was rendered and inspected for readability. Native Excel was not used for verification.
