# USB Gadget — CDC-ECM / NCM Network Card Emulation

## Problem

Today PXE needs a dedicated Ethernet between Pi and target NIC. That is another cable and another NIC on the Pi. Many firmwares can boot from a **USB network adapter** if the gadget speaks a supported class.

## Linux gadget building blocks

ConfigFS functions (same pattern as existing HID/MS):

| Function | Module | Notes |
|---|---|---|
| `ncm.usb0` | `usb_f_ncm` | Preferred (newer, better perf) |
| `ecm.usb0` | `usb_f_ecm` | Wider legacy support |
| `rndis.usb0` | `usb_f_rndis` | Windows-oriented; some UEFI ignore it |

On the Pi side this creates `usb0` (or similar) — run dnsmasq/proxy-DHCP/TFTP/HTTP on **that** interface instead of `eth-boot`.

### Composite layout (proposed)

```
configs/c.1/
  hid.usb0      # keyboard (keep)
  hid.usb1      # mouse (keep)
  ncm.usb0      # NEW — network
  mass_storage  # optional; may drop during netboot to free BW
```

Endpoint/bandwidth budget on DWC2 is tight — validate enumeration on each target.

## Boot flow (cable-free)

1. Target firmware: enable USB network boot / UEFI HTTP over USB NIC
2. Pi offers DHCP + iPXE on gadget `usb0`
3. Same catalog/HTTP stack as Feature 1
4. After kernel has net: continue NFS/iSCSI (Feature 7) over the same USB link **or** switch to real NIC if present

## Research tasks

- [ ] Survey test machines: Dell/HP/Supermicro/desktop UEFI — “USB Network” boot entry?
- [ ] Measure iperf3 Pi↔target over NCM vs GbE
- [ ] Confirm iPXE `usbnet` / native UEFI drivers
- [ ] Interaction with existing mass-storage LUN rebind (UDC cycle)

## Acceptance

- Demo: unplug target RJ45; still PXE into Alpine via USB OTG alone on at least one board
- If zero boards support it: document negative result and keep Ethernet path as primary (research still valuable)
