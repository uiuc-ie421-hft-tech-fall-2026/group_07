# Feature 6 — USB OTG Gadget Extensions

**Science hook:** USB device modes depend on controller and target firmware enumeration; see the [datacenter science primer](../../group_07_project-main/docs/datacenter-science.md).

> **Platform note (2026-12-11):** written for a single Raspberry Pi 4. The platform is now an Orange Pi 4 Pro hub with a Raspberry Pi 3B+ capture node and a Pico input emulator; see [ARCHITECTURE.md](../ARCHITECTURE.md) and [BOM-AND-PORTS.md](../BOM-AND-PORTS.md). HID has moved to the Pico. The hub exposes a UDC and its running gadget has HID and mass storage functions, but NCM target enumeration and the physical Type-C path remain unverified.

`python3 scripts/probe_usb_ncm.py` is a read-only preparation check. On the
hub's current `6.6.98-vendor-sun60iw2` kernel, `CONFIG_USB_F_NCM` and
`CONFIG_USB_CONFIGFS_NCM` are built in, a UDC is present, and neither an NCM
function nor `usb0` exists. The probe never creates a gadget function, assigns
an address, runs DHCP, or claims the target enumerated a USB NIC. Firmware
USB-network boot and OS-stage NCM still need a target-side test.

**Idea:** The Pi already presents as a composite USB device (keyboard, mouse, mass storage) via ConfigFS (`scripts/usb_gadget.sh`). If the target BIOS supports **USB network boot** (CDC-ECM / NCM / RNDIS), we can PXE/iPXE **without a second Ethernet cable** to the target NIC. Also research JTAG/debug and other useful gadget functions over the same OTG link.

**Baseline:** HID + mass storage only. UDC rebind already used when swapping LUN backing files.

## Sub-plans

| Doc | Scope |
|---|---|
| [USB NCM compatibility](NCM-COMPATIBILITY-2026-12-18.md) | Current board matrix, Linux target probe and endpoint budget |
| [01-cdc-ncm-ethernet.md](01-cdc-ncm-ethernet.md) | Emulate USB NIC; PXE over gadget; save a wire |
| [02-jtag-debug-protocols.md](02-jtag-debug-protocols.md) | USB JTAG / vendor debug; other debug-over-USB |
| [03-other-gadgets.md](03-other-gadgets.md) | Useful extra gadget functions to consider |

## Success criteria

- [ ] Research note: which of our test boards enumerate USB net in firmware vs OS-only
- [ ] If supported: iPXE over CDC-NCM without target RJ45 connected
- [ ] Document composite descriptor limits (Pi USB2 OTG bandwidth / endpoint budget)
- [ ] Clear fallback: keep physical NIC path when firmware ignores USB net

## Risk

USB2 OTG is shared with HID + storage — bulk boot traffic will contend with virtual media. Prefer NCM for boot, then tear down or idle the net function after pivot to NFS/iSCSI if using a real NIC; or accept slower transfers for cable-free demos.
