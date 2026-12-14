# Pico input emulator firmware

CircuitPython firmware that turns an RP2040 Pi Pico into the USB keyboard and mouse the target sees. The hub drives it over UART; the protocol and wiring are in [docs/HID-LINK.md](../../docs/HID-LINK.md).

**This has not been run on a Pico.** The frame parser and the release-on-silence logic are covered by `make test-pico-hid` on the host. USB enumeration, boot-protocol behaviour in firmware setup screens, and the UART pins are unverified and are the first things to check on hardware.

## Install

1. Flash CircuitPython for the Pico (8.x or later, for `usb_hid.enable(..., boot_device=1)`).
2. Copy `boot.py` and `code.py` to the `CIRCUITPY` drive.
3. Power-cycle the Pico. `boot.py` only takes effect at power-up.

After that the Pico no longer shows a drive or serial console, so the target sees only a keyboard and mouse. To get them back for editing, hold **GP15 to ground** while plugging it in.

## First checks on hardware

- The target lists one keyboard and one mouse and nothing else.
- Keys work in the firmware setup screen, not only in an OS.
- The onboard LED is lit while the hub is running and goes out within a second of stopping it.
- Hold a key in the console, then stop `kvm-web`: the key is released on the target within a second.

## Why CircuitPython

It provides a boot-protocol HID keyboard and a way to hide the storage and serial interfaces without a build toolchain, and the logic can be tested on a PC. If input latency or boot compatibility turns out to be a problem, the same protocol can be reimplemented with the Pico SDK and TinyUSB without changing the hub.
