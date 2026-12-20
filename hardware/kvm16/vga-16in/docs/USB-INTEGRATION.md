# Rear USB connections — required extension

The complete KVM needs sixteen rear-exiting captive USB leads, each ending in a USB-A male plug at its server. Number the leads USB01–USB16 to match VGA01–VGA16. Fixed leads and keyboard/mouse **plus virtual media** are confirmed requirements. The existing five PCBs implement VGA switching only: the separate [USB selector prototype](../../usb-16in/README.md) has a schematic, preliminary placement and ideal circuit checks. Its differential routing and hardware qualification are still open. The current system BOM and verification report must not be treated as a complete USB KVM release.

## Mechanical allocation

The updated 1U rear concept reduces VGA center pitch to 24 mm and reserves a 24 × 32 mm region at the right for one bundled USB cable entry. All sixteen leads exit through this region. This is a hardware allocation, not a selected gland or machining cutout. Choose cables and a split entry/edge protection system together, measure the actual sixteen-cable bundle, and provide internal strain relief for each lead. A single loose grommet is not strain relief. Preterminated leads may require a split entry or threading their unterminated inner ends before board termination.

The VGA hood assumption remains 22 × 38 mm after rotation, now with just 2 mm between adjacent envelopes. Trial-fit plugs and retention-screw access. If a cable entry with adequate strength cannot fit this reserved region, adjust port pitch/hoods or use the revised 2U panel. The USB selector, Pi and capture device still require measured internal placement; the five-board floor allocation covers only VGA and its provisional wiring.

## Electrical architecture

The server is the USB host and the Pi's gadget-capable port is the USB device. A normal downstream USB hub does not connect one device to sixteen independent hosts. [Microchip's host overview](https://developerhelp.microchip.com/xwiki/bin/view/applications/usb/how-it-works/hosts/) describes the single-host bus model and host-supplied power.

Required path: **Pi USB device port → independently disconnectable 1-of-16 USB selector → selected captive lead → selected server USB host port**. Preserve the composite HID and mass-storage interface. Unselected servers see a disconnected USB device; persistent keyboard emulation on every server is outside this baseline. USB selection must follow the same channel number as VGA.

- Route D+/D− as a differential pair using USB-suitable shielded cable and a controlled-impedance PCB path. Do not repurpose the VGA TS3V340 circuits or their harness lands for USB.
- Keep all sixteen host VBUS wires separate. Do not join them, use them as a common supply, or connect them directly to the separately powered Pi's 5 V rail. Provide selected-host VBUS detection and suitable reverse-current isolation according to the actual Pi/device interface. Ground/shield treatment needs its own layout review; this is not galvanic isolation.
- Power the Pi/capture chain locally. Audit the actual Pi model's gadget port, power input, VBUS detection and backfeed behavior before wiring it. Do not simply omit VBUS and assume enumeration works.
- Default the USB selector disconnected at power-up, on invalid selection and on controller failure. Disconnect before changing channel; never allow two host data buses to be joined.
- Target USB 2.0 high speed for useful virtual-media performance, but do not assign a 480 Mbit/s rating until the full path is qualified. HID-only enumeration is not sufficient validation.

The USB selector uses fifteen TC7USB40FT switches, with four devices in the selected differential path. Qualify that complete path at the longest cable length. See the [selector circuit and BOM](../../usb-16in/README.md).

## Software and virtual-media switching

The appliance uses a separately powered Pi 4B with USB-C in gadget mode. Its composite gadget provides keyboard, mouse and virtual media. Check the deployed gadget descriptors against the [selector power and startup requirements](../../usb-16in/docs/WIRING.md#startup-and-switching).

The [control plan](../../usb-16in/tools/control_sequence.py) blocks switching with attached media. Eject the media, release held keys and buttons, then unbind the gadget and disable the paths before changing the address. Reconnect only after selected-host presence is stable. The GPIO service and real-host timing still need qualification.

## Remaining deliverables and qualification

1. Measure the allocated selector, harness and Pi/capture assembly in the chassis.
2. Route the differential pairs and verify the stackup, placement and cable restraints. The selector prototype provides the schematic and preliminary placement.
3. Implement coordinated VGA/USB selection with writable-media safeguards.
4. Verify no host VBUS backfeed or data-path overlap, including power loss and reset.
5. Test BIOS keyboard control, mouse, boot from virtual media and long read/write transfers at every port; compare transferred data checksums. Verify repeated switching and measured USB signal integrity at the longest cable length.

The VGA and USB validators cover ideal connectivity and switching logic. Record physical measurements, enumeration and transfer results separately.
