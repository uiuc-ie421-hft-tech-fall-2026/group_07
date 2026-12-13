# Wiring, board power and port numbering

## Sixteen rear host leads

Each J1–J16 has five top-side solder lands. Match its number to VGA01–VGA16 and label the server-end USB-A plug. Pin identities are electrical, not connector-view drawings; verify the molded plug with a meter before terminating.

| Land | USB-A identity | Connection |
| --- | --- | --- |
| 1 | Pin 1, VBUS | That server's sensing resistor only |
| 2 | Pin 2, D− | That server's switched data pair |
| 3 | Pin 3, D+ | That server's switched data pair |
| 4 | Pin 4, GND | Common ground |
| 5 | Shield/drain | Ground and chassis bonding per assembly |

Use USB 2.0 shielded cable and keep D+/D− twisted to the termination. Do not identify wires by color alone. No additional 90 Ω shunt termination or D+/D− pull-up/pull-down belongs on this board; those functions belong to the USB endpoints. Individually restrain the sixteen leads; a rear grommet alone does not take cable-pull loads.

## Pi data connection J17

In the appliance, the BMC carrier feeds the Pi 4B through J1 pins 2 and 4. The standalone selector can use a PoE HAT. Use a short, Pi-only modified USB 2.0 A-to-C cable, retaining the molded USB-C plug and its existing CC arrangement. Remove the USB-A end and wire D−→J17.1, D+→J17.2, GND→J17.3 and shield/drain→J17.4. Plug the USB-C end into the Pi's device port. **Individually insulate the unused VBUS conductor and leave it disconnected from this board and every host.** On a powered Pi, that loose conductor can itself be at 5 V; do not treat it as a harmless dead wire. No new CC resistor or user-accessible generic USB-C output is specified.

The [Pi 4 reduced schematic](https://pip-assets.raspberrypi.com/categories/545-raspberry-pi-4-model-b/documents/RP-008345-DS-1-raspberry-pi-4-reduced-schematics.pdf?disposition=inline) connects Type-C VBUS to the Pi's 5 V rail. This is why a host power wire must not pass through the selector into the Pi. The [official OTG application note](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009276-WP-1-Using%20OTG%20mode%20on%20Raspberry%20Pi%20SBCs) documents USB-C device-mode use. Configure `dtoverlay=dwc2,dr_mode=peripheral` and test both plug orientations.

## Board power J19

In the appliance, connect carrier J9.1 (5 V) to selector J19.1 and J9.2 (GND) to J19.2. With a standalone PoE HAT, supply these pins from the Pi header instead. F1 protects this board's branch and U19 generates its own 3.3 V. For standalone use, reserve 100 mA of the actual HAT's remaining 5 V budget for planning, and measure the assembled draw. This allocation is not the Pi/capture/whole-chassis budget. Do not parallel U19 with the Pi's 3.3 V regulator or feed J19 from any server USB lead. Verify voltage, header access and available current for the actual HAT model before assembly.

## Control J18

| Land | Signal | Direction relative to Pi |
| --- | --- | --- |
| 1 | GND | Common |
| 2–5 | GPIO_S0…GPIO_S3 | Outputs; binary channel minus one |
| 6 | GPIO_REQUEST | Output; low disconnects USB |
| 7 | PI_HOST_ABSENT | Input; **low means selected host present** |
| 8 | PI_3V3 | Pi-domain status pull-up supply only |
| 9 | GND | Common |

In the appliance, wire carrier J8 straight through to selector J18, pins 1–9. S0/S1 use BCM5/6 (header pins 29/31). S2/S3 use BCM23/24 (pins 16/18). BCM12/13 (pins 32/33) drive the fans. USB_REQUEST uses BCM21 and USB_HOST_ABSENT uses BCM22. Keep optional application overrides for CMOS clear, power LED and reset on BCM22/23/27 disabled with this carrier. GPIO17 stays reserved for the power button. See the [complete carrier GPIO table](../../appliance/docs/BMC-BOARD.md#gpio-map-bcm).

## Startup and switching

Start with USB_REQUEST and every VGA enable low. Disconnect/unbind the USB gadget before changing any address bit. Share one controller lock across both subsystems. A switch while virtual media is attached must be refused until that media is safely ejected; this includes remote writable disks. Release keys/buttons before detaching. Retain a deliberate disconnect interval, then set the new address, wait for the selected presence detector to settle, and reconnect only if present. Host enumeration takes longer than the mux's nanosecond switching time.

For this self-powered assembly, use gadget `bmAttributes=0xC0` and `MaxPower=2` mA, without advertising remote wake until implemented. The existing application script's bus-powered `0xA0` is not the final configuration for this board. Change descriptors while UDC is unbound. The supplied control plan is testable sequencing logic, not a running GPIO service; application integration and host-loss monitoring still need implementation before use.
