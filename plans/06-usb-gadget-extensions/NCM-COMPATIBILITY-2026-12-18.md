# USB NCM boot compatibility, 2026-12-18

Keep wired PXE as the lab default. Neither server has a recorded USB network
boot or Linux NCM enumeration. The Orange Pi's kernel and controller checks
only cover the gadget end of the cable.

| Lab target | USB network option in firmware | Linux NCM netdev | DHCP / loader over USB | Alpine with host RJ45 disconnected |
|---|---|---|---|---|
| x10 (Supermicro X10DRU) | Unknown | Untested | Untested | Untested |
| x9-lab (record exact model at test time) | Unknown | Untested | Untested | Untested |

## Why the boot loader matters

[EDK II includes a CDC-NCM DXE driver](https://github.com/tianocore/edk2/blob/master/MdeModulePkg/Bus/Usb/UsbNetwork/UsbCdcNcm/UsbCdcNcm.inf).
Whether a vendor ships and enables it is specific to the firmware build.
An onboard PXE option or support for a particular USB Ethernet dongle
does not establish support for this composite gadget.

[iPXE has a native NCM driver](https://dox.ipxe.org/ncm_8c_source.html).
The lab's [netboot script](../../group_07_project-main/scripts/netboot_setup.sh)
serves `snponly.efi` on UEFI and `undionly.kpxe` on BIOS. Those
[build targets](https://ipxe.org/appnote/buildtargets) reuse a firmware
network interface. The firmware must first discover the link and fetch
the loader. A separately booted iPXE image with native NCM support would
test a different path. Keep that result separate from firmware PXE.
The existing loader choice also avoids a recorded X9 wired NIC hang.

## Composite device budget

The [gadget setup](../../group_07_project-main/scripts/usb_gadget.sh) sets
USB 2.0 and keeps two HID functions. For upstream Linux 6.6, each
[HID](https://github.com/torvalds/linux/blob/v6.6/drivers/usb/gadget/function/f_hid.c)
uses interrupt IN and, by default, interrupt OUT. [Mass storage](https://github.com/torvalds/linux/blob/v6.6/drivers/usb/gadget/function/f_mass_storage.c)
adds bulk IN and OUT. [NCM](https://github.com/torvalds/linux/blob/v6.6/drivers/usb/gadget/function/f_ncm.c)
adds bulk IN and OUT plus interrupt IN for notifications.

| Profile | IN | OUT | Notes |
|---|---:|---:|---|
| kvm | 3 | 3 | Default with storage |
| netboot | 4 | 3 | First NCM trial, storage absent |
| full | 5 | 4 | Storage and NCM contend for the link |

Counts exclude shared endpoint zero and assume the upstream HID defaults.
Verify descriptors on the vendor kernel and check UDC bind errors before
inferring capacity. The controller must support the endpoint types and
directions. A profile change disconnects every function. Never rebind
while an image, network root or work disk depends on the gadget.

## Evidence to collect in an approved maintenance window

1. Record board, BIOS revision, boot mode, firmware network settings, target
   port, cable and hub kernel. Verify independent recovery access. Save the
   hub's `python3 scripts/probe_usb_ncm.py` JSON and the dry-run profile
   plan. Follow the [operator guide](../../group_07_project-main/docs/USB-NCM.md)
   for profile selection and restoration. Leave the management path alone.
2. With the gadget connected to an already running Linux target, run
   `python3 scripts/probe_usb_ncm.py --target` there. Save the JSON plus
   `lsusb -t`. The [Linux host driver](https://github.com/torvalds/linux/blob/v6.6/drivers/net/usb/cdc_ncm.c)
   must bind and expose a netdev for `linux_netdev`. Check the physical USB
   path against the candidate in the report. Record throughput separately
   with a controlled iperf3 comparison over USB and wired Ethernet.
3. For a firmware trial, isolate the host data path from wired PXE while
   keeping BMC recovery available. Use just the USB boot config on the
   hub (`usb0`, 192.168.68.1/24). Capture the boot menu and correlate the
   gadget host MAC with DHCP, TFTP loader and HTTP boot requests. Check
   that the rescue kernel regains this link after firmware hands it off.
4. Count cable-free boot only after Alpine starts with no host Ethernet
   fallback. Record the last successful step, time and evidence on failure.
   Restore the original profile, boot network and cabling, then verify
   HID and media. A missing boot entry is specific to that setup. If Linux
   alone succeeds, record OS-stage connectivity and retain wired boot.
