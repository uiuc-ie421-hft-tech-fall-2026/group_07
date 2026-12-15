# Pico input emulator firmware

CircuitPython firmware that turns an RP2040 Pi Pico into the USB keyboard and mouse the target sees. The hub drives it over UART and the Pico reports back on the same line: whether the target has enumerated it, the keyboard lock LEDs and its firmware version. The protocol and wiring are in [docs/HID-LINK.md](../../docs/HID-LINK.md).

Firmware version 1.1 (`FIRMWARE_VERSION` in `code.py`): status channel and absolute pointer. 1.0 had neither; a hub shows it as `no_status`, never `ready`.

**This has not been run on a Pico.** The frame parser, the release-on-silence logic, the status frames, the lock-LED reading and the absolute pointer are covered by `make test-pico-hid` on the host, which also checks `boot.py`'s absolute pointer descriptor against the frame. USB enumeration, `supervisor.runtime.usb_connected`, the keyboard output report, boot-protocol behaviour in firmware setup screens and the UART pins are unverified and are the first things to check on hardware.

## Install

1. Flash CircuitPython for the Pico (8.x or later, for `usb_hid.enable(..., boot_device=1)` and `Device.get_last_received_report`).
2. Copy `boot.py` and `code.py` to the `CIRCUITPY` drive.
3. Power-cycle the Pico. `boot.py` only takes effect at power-up.

After that the Pico no longer shows a drive or serial console, so the target sees only a keyboard and two pointers. To get them back for editing, hold **GP15 to ground** while plugging it in.

If a target's firmware setup screen misbehaves with the second pointer, set `ABSOLUTE_POINTER = False` in `boot.py`. The Pico then reports no absolute pointer and the console keeps relative mode.

## First checks on hardware

- The target lists one keyboard and two mice (relative and absolute) and nothing else.
- Keys work in the firmware setup screen, not only in an OS.
- The onboard LED is lit while the hub is running and goes out within a second of stopping it.
- Hold a key in the console, then stop `kvm-web`: the key is released on the target within a second.
- With GP0 wired to the hub's RX, `/api/agent/observation` shows `"input":{"ready":true,"state":"ready",…}` and `"firmware":"1.1"`, and `sequence` changes between requests.
- Unplug the Pico's USB from the target: within 1.5 s `state` is `stale` (the Pico is unpowered). With the target merely off but its USB still powered, `state` is `not_enumerated`.
- Disconnect the hub TX wire: `state` becomes `not_receiving` within about a second.
- Toggle Caps Lock and Num Lock on the target (from its own keyboard or from the console): `emulator.leds` and the console's "Lock keys" note follow within a status interval, also in the firmware setup screen if it drives the LEDs.
- Turn on **Absolute pointer** in the console: the target's cursor lands where the console's is, at all four corners of the picture, in an OS and in a graphical firmware setup screen. Drag off the video: the button is released.
- `rx_errors` stays at 0 over an hour of use; if it climbs, the line is noisy.

## Why CircuitPython

It provides a boot-protocol HID keyboard and a way to hide the storage and serial interfaces without a build toolchain, and the logic can be tested on a PC. If input latency or boot compatibility turns out to be a problem, the same protocol can be reimplemented with the Pico SDK and TinyUSB without changing the hub.
