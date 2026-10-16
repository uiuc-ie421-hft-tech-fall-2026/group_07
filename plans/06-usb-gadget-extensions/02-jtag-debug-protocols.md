# USB Gadget — JTAG & Debug-over-USB

## Problem

Beyond HID and storage, low-level debug (JTAG, vendor BMC USB debug, serial gadgets) could expose firmware/CPU state when even HDMI and BMC KVM fail. Worth researching what is **practically** emulatable from a Pi OTG port.

## Research areas

### 1. USB serial (CDC-ACM)

- Already common: `usb_f_acm` presents a serial port
- Target OS/firmware may treat as COM port; useful for bootloader consoles
- Overlaps BMC SOL — but works on boards **without** BMC if firmware UART is remapped (rare) or OS is up

### 2. CMSIS-DAP / USB-JTAG gadgets

- Open-source firmware (DapperMime, etc.) usually runs on MCU, not as Linux ConfigFS function
- Pi as host to an external CMSIS-DAP is easier than Pi-as-JTAG-gadget
- **Likely conclusion:** external debug probe on Pi USB **host** port (not OTG gadget) pointed at target header — different architecture

### 3. Vendor “USB debug” / DBGP / EHCI debug port

- Intel USB debug class / NetSync-style — platform specific, often needs BIOS enable and special drivers
- Document whether any lab board exposes it

### 4. USB DFU / firmware update gadgets

- Useful if target SoC supports DFU recovery; uncommon on x86 servers

## Practical recommendation

| Priority | Path |
|---|---|
| High | CDC-NCM (boot) + keep HID/MS |
| Medium | CDC-ACM serial gadget for OS-level console experiments |
| Low (research only) | True JTAG — prefer Pi as **host** to a probe, not gadget-emulated JTAG |
| Watch | Vendor Redfish/USB debug features on server BMCs |

## Acceptance

- Written findings: what ConfigFS can vs cannot do on Pi 4 for debug
- Decision recorded: pursue / defer JTAG for this course project
