# Fabrication and qualification boundary

## Selected switch footprint

The [Toshiba TC7USB40FT datasheet](https://toshiba.semicon-storage.com/info/TC7USB40FT_datasheet_en_20230516.pdf?did=14052&prodName=TC7USB40FT) specifies a dual USB switch, powered-off protection and an active-low enable. The [manufacturer land pattern](https://toshiba.semicon-storage.com/content/dam/toshiba-ss-v3/master/en/semiconductor/design-development/package-detail/Pkg_paddim/Package_Pad_TSSOP14_20.gif) permits 0.23–0.35 mm land width at 0.65 mm pitch. This design uses 0.35 × 1.20 mm lands, leaving 0.30 mm nominal clearance. Inspect unmasked solder joints for bridges; satisfying nominal geometry is not assembly qualification.

Four switch elements lie in each data path. Their typical single-device bandwidth does not establish the assembled USB rate. The approximately 18 Ω typical aggregate on-resistance per line, package capacitance, split-pair launches and cable parasitics all matter. No 480 Mbps guarantee is made.

## Work required before fabrication release

1. Obtain actual board thickness, copper weight and dielectric information. Derive and review 90 Ω differential routing geometry for that stackup. The 0.30 mm manufacturing minimum is not an impedance specification.
2. Complete differential routing with symmetric short launches, continuous return paths, length/skew checks and no unnecessary data-path rivets. Complete power/control routing without cutting USB reference returns. Count every interlayer rivet; the per-board maximum remains50. The supplied placement is not routed and has no valid final rivet count.
3. Run fresh native KiCad ERC, PCB DRC, schematic parity, copper connectivity and fabrication-rule checks on the actual routed files. Preserve actual failures; do not exclude unrouted connections to obtain a nominal pass.
4. Freeze the Pi/PoE-HAT, selector-board and capture placement in a measured enclosure, including cable bends and header access. The VGA floor diagram does not establish room for this extra board.
5. Confirm host VBUS separation from every other host and all local power rails. Check board unpowered/Pi powered, Pi unpowered/hosts powered, selected host off, and control unplugged conditions. Measure actual sense loads and absence response time.
6. Bring up a single switch, then the full four-stage path with the longest intended cables. Check both C-plug orientations, boot keyboard input, mouse enumeration, installation-media boot and checksum-verified sustained transfers on all16 ports. Check the USB high-speed eye/impedance as appropriate; ordinary connectivity tests are insufficient.
7. Exercise channel changes, host loss, reboot and media-ejection refusals. Verify no cross-host attachment during selector changes and no retained keys. There is no independent hung-controller watchdog in this revision.

## Protection and scope

This prototype follows the preceding no-external-ESD variant. It contains IC-level protection but no added connector ESD clamps; it is not an IEC ESD or hot-plug qualification. Power separation is not galvanic isolation: all host/Pi grounds are common. VBUS sensing indicates presence and does not certify a valid voltage range.

The [LVC244A](https://www.ti.com/lit/ds/symlink/sn74lvc244a.pdf) provides powered-off input/output behavior for the GPIO interface. [DMN2056U](https://www.diodes.com/datasheet/download/DMN2056U.pdf) gates separate each host power wire from local sensing logic. Neither replaces physical inspection and power-state testing of the built board.
