# KVM16: 16-server KVM/BMC appliance

| Folder | What it is |
| --- | --- |
| [`appliance/`](appliance/README.md) | The 1U/2U rack box: Pi 4B controller, BMC board, power, and waterjet flats (was `kvm16-bmc`). |
| [`vga-16in/`](vga-16in/README.md) | 16:1 VGA tree built from five 4:1 modules (was `vga-switcher-16in`). |
| [`usb-16in/`](usb-16in/README.md) | 1-of-16 USB selector board (was `usb-switcher-16in`). |

Verification reports:

- [`CARRIER-VERIFICATION-2026-12-17.md`](CARRIER-VERIFICATION-2026-12-17.md) — independent static verification of the carrier/interface PCB: unrouted state, input-sense backfeed, power architecture, process rules and connector/GPIO consistency.
- [`VGA-SWITCHER-VERIFICATION-2026-12-17.md`](VGA-SWITCHER-VERIFICATION-2026-12-17.md) — independent static verification of the 16-input VGA tree, USB-selector integration gaps and checker coverage.

The VGA module board is [`../vga-switcher/4in-no-esd`](../vga-switcher/4in-no-esd/README.md).
