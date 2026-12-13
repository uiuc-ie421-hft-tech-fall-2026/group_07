# Sixteen-input system assembly

These instructions cover the five VGA modules. The rear panel also reserves space for sixteen captive USB leads. The [USB selector prototype](../../usb-16in/README.md) has its own wiring, control sequence and qualification status. Terminate the server USB leads on the separate selector and keep each host VBUS independent. See the [USB integration notes](USB-INTEGRATION.md).

## Board copies and identifiers

Build five identical copies of `../../../vga-switcher/4in-no-esd/vga4.kicad_pcb`. Mark the chassis locations B1, B2, B3, B4 and M1. Component references are local to each board: `B2.U1` and `M1.U1` are different physical devices. Board land labels in `harness-wiring.csv` use the same convention. Use the module's numbered assembly drawing, harness-land map and rivet schedule for exact land coordinates.

There are 125 SMD devices total, including 30 TS3V340DR switches, five DMN2056U-7 transistors and five CC0805KRX5R7BB106 bulk capacitors. No ESD devices or their pads are present. Every board uses 49 rivets; the 245 total applies to five separate boards. Do not combine these layouts into one panel and assume the shop treats it as five boards without confirming its counting/manufacturing practice.

## External sockets

Target a dedicated 1U enclosure using the [mechanical requirements](MECHANICAL.md) and vertical-socket panel concept. Keep the 2U drawing as the fallback if actual cable hoods, screws or chassis rails prevent 1U fit. These drawings are not machining templates.

Fit 16 input sockets and one output socket. Use the chosen L77HDE15S connector's actual mounting drawing and mating cable hoods to finalize panel pitch, opening, fixings and jackposts. Socket pin numbering is electrical identity; solder-cup and mating-face views are mirrored. Check every pin with a meter before attaching a server.

The panel or chassis must carry plugging forces. Strain-relieve each harness before it splits into the PCB's distributed solder lands; there is no board-mounted VGA connector. PCB land 16 means shell/drain, not an extra VGA contact. Bond connector shells to a conductive panel when used and follow the module's return wiring map.

## Wiring rules

- Inputs IN01–IN16: wire pins 1,2,3,5,6,7,8,10,12,13,14,15 and shell to the listed bank lands. **Leave input pins 4,9,11 unconnected and insulated.** In particular, never connect a server's pin-9 supply to local 5 V or another server.
- Internal HLINK1–HLINK4: direct wiring from each bank J5 to the corresponding M1 input. Pass the same seven signals and six returns/drain connections. **Omit pins 4,9,11**, including the bank output's locally powered pin 9. Do not fit an HD15 plug/socket just to join these PCBs unless explicitly redesigning the harness BOM.
- Output HOUT: wire M1.J5 to the external output socket. This harness also connects pin 9 to M1's fused local 5 V. Pins 4 and 11 remain unused. Keep the converter separately powered; its VGA input must not backfeed local pin-9 power.
- Use one 75-ohm miniature coax for each R/G/B link: pin 1 core with pin 6 shield, pin 2 with pin 7, pin 3 with pin 8. There are 63 separate coax sections across the 21 harnesses. Preserve shielding close to the solder joints. Lengths remain TBD until the actual chassis is measured.
- Run HS/VS and DDC with nearby grounds. Do not add 75-ohm shunt resistors at intermediate bank outputs or M1 inputs. Do not tie all SDA/SCL wires together.
- Do not add repeated DDC pullups on every PCB. Determine source/converter pullups and measure the assembled bus before deciding whether any additional pullup is needed.

Pin 9 on each module's input land is already isolated. Omitting it from internal harnesses is an explicit assembly rule that also prevents accidental use as an inter-board supply bus.

## Power and control

Supply all five J6 inputs in parallel from one regulated 5 V ±2% source, with common ground. The BOM reserves at least 0.5 A for the switcher; Pi/converter requirements are separate. Route the feed through each board's own J6 and fuse. Do not daisy-chain power through VGA pin 9, bypass individual board fuses, or parallel the five 3.3 V regulator outputs.

Follow `control-power-wiring.csv` for J7. Shared S0/S1 fan out to the four bank inputs through the resistors already on each PCB. S2/S3 go only to M1. Each bank and M1 has its own active-high enable. Keep J7.6 unused. Use 3.3 V GPIOs with a common ground; no 5 V control outputs.

Request GPIOs with enables initially low, use a single application/process lock over selection changes, and drive all enables low on errors or shutdown. The standalone control plan is not yet wired into the KVM application's GPIO configuration. An actively driven high boot GPIO overrides a board's pulldown, so choose pins/startup configuration accordingly.

## Bring-up

1. Validate one bare assembled module using its own instructions. Check all rivets and all 16 source pin-9 isolation paths in the complete chassis.
2. Test two modules in cascade on a bench, with short RGB coax links and no intermediate termination. Use the real external cable and converter. Measure full-white RGB amplitude, black level, edges and ringing at the terminated output; compare direct and four-switch paths.
3. Verify text/firmware capture, sync polarity/mode changes and DDC reads. Cold-boot and warm-reset with the source selected; also try selecting a server that booted unselected. Record the earliest VGA frame relative to BMC initialization. If firmware requires persistent monitor detection, revisit per-input EDID emulation. Determine upper usable resolution/refresh empirically; there is no assigned 16-input bandwidth rating.
4. Only after the cascade test passes, populate and integrate the remaining modules. Check the mapping for all 16 panel labels and every selector code, then test all transitions.
5. Confirm unselected sources remain isolated; disable output before manipulating harnesses. This version has no external connector ESD protection and makes no hot-plug qualification claim.

Do not order a custom rear-panel cutout until chassis dimensions and real cable-hood clearance are confirmed.
