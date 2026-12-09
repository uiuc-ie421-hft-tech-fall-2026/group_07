# Wiring, PoE power and port numbering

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

The confirmed Pi is powered by a **PoE HAT**. Use a short, Pi-only modified USB 2.0 A-to-C cable, retaining the molded USB-C plug and its existing CC arrangement. Remove the USB-A end and wire D−→J17.1, D+→J17.2, GND→J17.3 and shield/drain→J17.4. Plug the USB-C end into the Pi's device port. **Individually insulate the unused VBUS conductor and leave it disconnected from this board and every host.** On a powered Pi, that loose conductor can itself be at 5 V; do not treat it as a harmless dead wire. No new CC resistor or user-accessible generic USB-C output is specified.

The [Pi 4 reduced schematic](https://pip-assets.raspberrypi.com/categories/545-raspberry-pi-4-model-b/documents/RP-008345-DS-1-raspberry-pi-4-reduced-schematics.pdf?disposition=inline) connects Type-C VBUS to the Pi's 5 V rail. This is why a host power wire must not pass through the selector into the Pi. The [official OTG application note](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009276-WP-1-Using%20OTG%20mode%20on%20Raspberry%20Pi%20SBCs) documents USB-C device-mode use. Configure `dtoverlay=dwc2,dr_mode=peripheral` and test both plug orientations.

## Board power J19

J19.1 takes local 5 V from the PoE-powered Pi header's 5 V rail; J19.2 is ground. F1 protects this board's branch and U19 generates its own 3.3 V. Reserve 100 mA of the actual HAT's remaining 5 V budget for planning, and measure the assembled draw. This allocation is not the Pi/capture/whole-chassis budget. Do not parallel U19 with the Pi's 3.3 V regulator or feed J19 from any server USB lead. Verify voltage, header access and available current for the actual HAT model before assembly.

## Control J18

| Land | Signal | Direction relative to Pi |
| --- | --- | --- |
| 1 | GND | Common |
| 2–5 | GPIO_S0…GPIO_S3 | Outputs; binary channel minus one |
| 6 | GPIO_REQUEST | Output; low disconnects USB |
| 7 | PI_HOST_ABSENT | Input; **low means selected host present** |
| 8 | PI_3V3 | Pi-domain status pull-up supply only |
| 9 | GND | Common |

Share only the four GPIO address sources with the VGA controller. These land nets feed USB input resistors/buffers; do not join the boards' internal output signals or regulator rails. The USB request is separate from every VGA enable. A tentative BCM mapping is S0=5, S1=6, S2=12, S3=13, bank enables=16/18/19/26, VGA output enable=20, USB request=21, USB absent input=22. Existing power-button **GPIO17 remains reserved**, matching the current application configuration and default. This is an allocation to check against the exact HAT and other GPIO users, not an installed configuration. Keep GPIO0/1 and2/3 free for HAT ID/I²C. Header breakout height must fit under the 1U lid.

## Startup and switching

Start with USB_REQUEST and every VGA enable low. Disconnect/unbind the USB gadget before changing any address bit. Share one controller lock across both subsystems. A switch while virtual media is attached must be refused until that media is safely ejected; this includes remote writable disks. Release keys/buttons before detaching. Retain a deliberate disconnect interval, then set the new address, wait for the selected presence detector to settle, and reconnect only if present. Host enumeration takes longer than the mux's nanosecond switching time.

For this self-powered assembly, use gadget `bmAttributes=0xC0` and `MaxPower=2` mA, without advertising remote wake until implemented. The existing application script's bus-powered `0xA0` is not the final configuration for this board. Change descriptors while UDC is unbound. The supplied control plan is testable sequencing logic, not a running GPIO service; application integration and host-loss monitoring still need implementation before use.
