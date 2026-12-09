# Rear USB connections — required extension

The complete KVM needs sixteen rear-exiting captive USB leads, each ending in a USB-A male plug at its server. Number the leads USB01–USB16 to match VGA01–VGA16. Fixed leads and keyboard/mouse **plus virtual media** are confirmed requirements. The existing five PCBs implement VGA switching only: **the USB selector has not been schematically designed, routed or validated**. The current system BOM and verification report must not be treated as a complete USB KVM release.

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

The [TI TS3USB221A](https://www.ti.com/lit/ds/symlink/ts3usb221a.pdf) illustrates a dedicated bidirectional USB 2.0 data switch with an enable input. It is **not a selected BOM part**: its fine-pitch package needs a check against the shop's 0.30 mm rules. A binary 16-way tree would contain 15 two-way switches and four in the selected path; the individual device bandwidth does not qualify that cascade. The USB PCB may require a different component/package or a separately fabricated module. Do not assume the original two-layer, 50-rivet board rules have already been met for this new subsystem.

## Software and virtual-media switching

`../../../../group_05_project-main/scripts/usb_gadget.sh` already creates keyboard, mouse and mass-storage functions. It currently advertises a bus-powered configuration with `bmAttributes=0xa0`; that needs review for the final separately powered device, along with MaxPower and wakeup behavior. No gadget script changes are included here because the actual USB power/interface design is not fixed.

Before switching away from a host, release pressed keys/buttons and safely detach virtual media. Block a channel change while writable media is active unless the user explicitly accepts forced disconnect; a USB disconnect can interrupt host writes. Then unbind/disconnect the gadget, open all USB paths, change both selectors, verify selected-host VBUS, attach the new path and rebind as appropriate. Allow the new server to enumerate. Timing and error recovery need implementation and testing with the selected controller; the existing VGA-only 1 ms sequence is not a USB switching protocol.

## Remaining deliverables and qualification

1. Freeze Pi model/interface and choose USB selector topology, power isolation and components.
2. Produce the USB schematic, PCB, complete component BOM and point-to-point USB wiring schedule. The new allowance CSV is not an order-ready BOM.
3. Implement coordinated VGA/USB selection with writable-media safeguards.
4. Verify no host VBUS backfeed or data-path overlap, including power loss and reset.
5. Test BIOS keyboard control, mouse, boot from virtual media and long read/write transfers at every port; compare transferred data checksums. Verify repeated switching and measured USB signal integrity at the longest cable length.

Until these steps are complete, only the VGA subsystem has electrical validation evidence. The rear drawings demonstrate a proposed allocation, not a finished USB-capable KVM.
