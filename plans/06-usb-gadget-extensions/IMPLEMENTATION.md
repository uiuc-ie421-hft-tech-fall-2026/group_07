# USB Gadget Extensions — Implementation Guide

## Goal

Extend `scripts/usb_gadget.sh` composite device with CDC-NCM (and optionally ACM); profile switching; research JTAG. Enable PXE without target RJ45 when firmware allows.

## Baseline

`usb_gadget.sh` creates `hid.usb0`, `hid.usb1`, `mass_storage.usb0` under `/sys/kernel/config/usb_gadget/pikvm`.

UDC rebind already used when changing LUN file from C++.

## WP1 — Research matrix (do first)

For each lab motherboard, record:

| Board | UEFI USB net boot? | OS sees NCM? | Notes |
|---|---|---|---|
| … | Y/N | Y/N | |

If all N for firmware boot, still ship NCM for **OS-stage** net and document PXE-cable still required.

## WP2 — Add NCM function

1. `modprobe usb_f_ncm` (and dependencies)
2. In gadget script:
   ```
   mkdir functions/ncm.usb0
   # set local mac / host mac if needed
   ln -s functions/ncm.usb0 configs/c.1/
   ```
3. After UDC bind, `usb0` appears — assign `192.168.66.1/24` (same as eth-boot **or** mutually exclusive)
4. dnsmasq listen on `usb0` when profile=netboot

**Conflict:** Do not run DHCP on both eth-boot and usb0 with same subnet unless bridged — pick one active boot iface via config `BOOT_IFACE=usb0|eth1`.

## WP3 — Profiles

`POST /api/usb/profile` `{ "profile": "kvm"|"netboot"|"full" }`

| Profile | Functions |
|---|---|
| kvm | HID + MS |
| netboot | HID + NCM (− MS) |
| full | HID + NCM + MS (if endpoints allow) |

Implementation:

1. Unbind UDC
2. Rewrite gadget config (script `scripts/usb_gadget_apply.sh <profile>`)
3. Rebind UDC
4. **Reopen** `/dev/hidg0` and `/dev/hidg1` inside kvm-web (FDs invalidate on UDC cycle)
5. Notify UI/agent over `/ws/agent` or audit event `usb_profile_changed` so clients **reconnect `/control`**
6. Audit + capability refresh

Endpoint exhaustion: if bind fails, fall back and return 500 with dmesg snippet.

## WP4 — ACM (optional)

Add `functions/acm.usb0` for serial gadget experiments; expose `/dev/ttyGS0` on Pi. Low priority vs NCM.

## WP5 — JTAG conclusion doc

After research (`02-jtag-debug-protocols.md`), write `findings.md`:

- ConfigFS cannot usefully emulate CMSIS-DAP on Pi 4
- Recommended: USB host probe on Pi type-A ports

## Integration with netboot

When `BOOT_IFACE=usb0`, Feature 1 dnsmasq/HTTP bind to usb0. Catalog unchanged.

## Test plan

- Enumerate on Linux target: `ip link` shows usb0/enx…
- iperf3 throughput vs GbE
- PXE attempt on supporting firmware
- Profile switch doesn’t break HID permanently (re-plug if needed — document)

## Risks

- USB2 ~effective 20–30MB/s shared — large images slow
- Some hosts need MS ejected before net works
- Windows RNDIS vs NCM quirks — prefer NCM for Linux/UEFI targets
