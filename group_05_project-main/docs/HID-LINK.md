# Input emulator link

The hub sends keyboard and mouse reports to an RP2040 Pi Pico over a serial line, and the Pico presents them to the target as a USB keyboard and mouse. This replaces the USB gadget endpoints (`/dev/hidg0`, `/dev/hidg1`) of the single-board layout, which stay as the default when no link is configured.

**Status:** the hub side is implemented and tested against a file standing in for the serial device. The Pico firmware's parser and release logic are tested on the host. Nothing here has been run on a Pico, an Orange Pi UART or a real target yet.

## Selecting the transport

| `KVM_HID_UART` | Transport | Reported by `/api/agent/observation` |
|---|---|---|
| unset | USB gadget on this board | `"input":{"transport":"gadget","ready":…}` |
| a serial device, for example `/dev/ttyS1` | Pico over UART | `"input":{"transport":"uart","ready":…}` |

`ready` means the hub could open its end. It does not prove the Pico is powered, running or enumerated by the target; the link is one-way today. The service user needs write access to the serial device (usually the `dialout` group).

## Wire format

115200 baud, 8 data bits, no parity, 1 stop bit, no flow control, 3.3 V logic.

```
0xA5 | type | length | payload[length] | crc8
```

`crc8` is CRC-8 with polynomial 0x07 and initial value 0, over `type`, `length` and the payload.

| Type | Length | Payload |
|---|---|---|
| `0x01` keyboard | 8 | modifiers, reserved (0), six key codes: the HID boot keyboard report |
| `0x02` mouse | 4 | buttons, dx, dy, wheel (signed 8-bit relative) |
| `0x03` release all | 0 | |
| `0x04` keepalive | 0 | |

A frame with an unknown type, a length that does not match its type, or a bad checksum is dropped, and the receiver resynchronises on the next `0xA5`.

## Behaviour

- **Hub.** Sends `release all` when it starts and when it shuts down, a `keepalive` every 250 ms, and `release all` when the last browser control socket closes. Writes never block the control loop: if the serial buffer is full the frame is dropped, and after a write error the device is reopened on the next send.
- **Browser.** Sums mouse motion and sends it at most every 8 ms (125 Hz, a USB mouse's report rate), split into steps of at most ±127 so a fast flick is not cut short by the report's range. Button and wheel events go at once, after any motion that preceded them. This keeps the serial line from filling up, so moves are rarely dropped.
- **Pico.** Releases every key and button at start-up and whenever it has seen no valid frame for one second while something is held. A key held on purpose, such as Delete during POST, stays down because the hub keeps sending keepalives.

The release rule is the safety property: a crashed hub, a pulled cable or a closed browser tab cannot leave a key held on the target.

## Wiring

| Hub | Pico |
|---|---|
| UART TX | GP1 (UART0 RX) |
| GND | GND |
| (reserved) UART RX | GP0 (UART0 TX), unused today |

The Pico's USB port goes to the target, which also powers it. Do not connect the hub's 5 V to the Pico's VBUS while it is plugged into the target.

## Not done

- A status channel from the Pico (enumerated or not, lock-key LEDs), so `ready` can mean more than "the hub opened its port".
- Absolute pointer mode. Movement is relative, as with the gadget.
- Choosing the hub's UART and confirming its device name on the Orange Pi 4 Pro.
