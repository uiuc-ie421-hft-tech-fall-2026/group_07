# Input emulator link

The hub sends keyboard and mouse reports to an RP2040 Pi Pico over a serial line, and the Pico presents them to the target as a USB keyboard and mouse. This replaces the USB gadget endpoints (`/dev/hidg0`, `/dev/hidg1`) of the single-board layout, which stay as the default when no link is configured. The Pico answers on the same line with status frames, so the hub knows whether the target has actually enumerated it.

**Status:** the hub side is implemented and tested against a pty standing in for the serial device, with status frames built by the firmware's own encoder. The Pico firmware's parser, release logic, status frames and absolute pointer are tested on the host, and `boot.py`'s absolute pointer descriptor is checked against the frame. Nothing here has been run on a Pico, an Orange Pi UART or a real target yet.

## Selecting the transport

| `KVM_HID_UART` | Transport | Reported by `/api/agent/observation` |
|---|---|---|
| unset | USB gadget on this board | `"input":{"transport":"gadget","ready":…,"evidence":…}` |
| a serial device, for example `/dev/ttyS1` | Pico over UART | `"input":{"transport":"uart","ready":…,"state":…,"emulator":…,"evidence":…}` |

`transport` only names the selected transport; it is not a readiness claim. Both transports also carry an `evidence` table separating:

- `configured_binding` — for the gadget, whether configfs is unconfigured, unbound or bound, and whether a USB device controller is available; for UART, that the emulator link is the selected binding;
- `host_attachment` — the current host state when there is current evidence, with `attached`, `configured` and `suspended` as tri-state booleans (`null` means unknown);
- `local_transport` — whether the hub's end of the selected transport is open;
- `transport_ready` — whether the transport is currently ready to carry input toward the target (`null` means unproven);
- `last_valid_emulator_report` — the last valid UART status frame even after it expires, or `null` for the gadget and before any status;
- `target_effect` — currently always `{"keystroke":"unobserved","evidence":null}`.

The last separation is deliberate: USB enumeration, an open `/dev/hidg*` endpoint, a written HID report and even a fresh emulator status are transport evidence, not proof that target firmware or an OS accepted a keystroke. `input.ready` is true only when `transport_ready` is affirmatively true; it still must not be read as an observed target-side input effect.

Over UART, `ready` is true only while the Pico's last status is less than 1.5 s old, says the target has configured its USB device, and says the Pico is receiving the hub's frames. `state` names the first thing that is missing:

| `state` | Meaning |
|---|---|
| `closed` | The hub cannot open its end of the serial line. |
| `no_status` | The line is open but no status frame has arrived since kvm-web started: firmware 1.0 (no status channel), a Pico that is not powered, or its TX not wired to the hub's RX. |
| `stale` | Status frames stopped arriving (Pico unplugged, reset or hung). |
| `not_enumerated` | The Pico runs but the target has not configured its USB device (target off, in a power state without USB, or cable). |
| `not_receiving` | The Pico has seen no valid frame from the hub for a second: check the hub TX to GP1 wire. |
| `ready` | Fresh status shows that this transport can carry input toward the target; it is still not an observed target effect. |

`emulator` is `null` until a status frame arrives, then the last one: `firmware` (`"1.1"`), `status_age_s`, `sequence`, `usb_configured`, `hears_hub`, `send_failed` (its last HID report could not be handed to USB), `absolute_pointer`, `rx_errors` (hub frames it dropped for a bad checksum) and `leds` (`num_lock`, `caps_lock`, `scroll_lock`, from the target's keyboard output report). A status that went stale is still shown, with its age, but it is diagnostic only: the hub stops treating its capabilities or state as current once it crosses the staleness limit.

For the USB gadget transport, the hub reads configfs `UDC` binding and the bound controller's `/sys/class/udc/*/state`. Kernel state strings are normalized to lowercase space-separated form. `not attached`, `configured` and `suspended` are distinct evidence. In the evidence table `configured` means the controller currently reports that active state; `suspended` stays distinct because input cannot flow then, even though USB suspension may retain the device's logical configuration. Linux has no separate `resumed` UDC state: a resumed configured link is observed when the controller reports `configured` again. Not every controller implements every state, so an unreadable or unfamiliar state is `unknown`/null rather than treated as either attached or detached. Even a `configured` gadget is only transport-ready; it says nothing about firmware or OS support for the input that follows.

The service user needs read and write access to the serial device (usually the `dialout` group).

## Wire format

115200 baud, 8 data bits, no parity, 1 stop bit, no flow control, 3.3 V logic. Both directions use the same framing:

```
0xA5 | type | length | payload[length] | crc8
```

`crc8` is CRC-8 with polynomial 0x07 and initial value 0, over `type`, `length` and the payload.

Hub to Pico:

| Type | Length | Payload |
|---|---|---|
| `0x01` keyboard | 8 | modifiers, reserved (0), six key codes: the HID boot keyboard report |
| `0x02` mouse | 4 | buttons, dx, dy, wheel (signed 8-bit relative) |
| `0x03` release all | 0 | |
| `0x04` keepalive | 0 | |
| `0x05` absolute pointer | 6 | buttons, x (16-bit little-endian), y (16-bit little-endian), wheel (signed 8-bit relative); x and y run 0..32767 across the screen |

Pico to hub (types with the top bit set):

| Type | Length | Payload |
|---|---|---|
| `0x81` status | 8 | sequence (wraps at 255), flags, keyboard LEDs, firmware major, firmware minor, bad frames (16-bit little-endian, saturating), reserved (0) |

Status flags: `0x01` the target configured the USB device (`supervisor.runtime.usb_connected`), `0x02` a valid frame from the hub arrived within the last second, `0x04` the last HID report could not be sent, `0x08` the absolute pointer is present. Keyboard LEDs are the HID output report: bit 0 Num Lock, 1 Caps Lock, 2 Scroll Lock.

A frame with an unknown type, a length that does not match its type, or a bad checksum is dropped, and the receiver resynchronises on the next `0xA5`. Each side knows only the other side's types, so a TX looped back to its own RX is ignored. Firmware 1.0 drops `0x05` like any unknown type, and a hub from before the status channel never reads the line, so old and new ends still work together for keyboard and relative mouse.

## Behaviour

- **Hub.** Sends `release all` as the first frame whenever it opens the link, again when it shuts down, a `keepalive` every 250 ms, and `release all` when the last browser control socket closes. All sockets share the target's keyboard and pointer; when one closes while others stay open, the hub releases only what that socket was the last to put down (with `release all` if no other socket is holding anything). No input frame can overtake the opening all-up on a reconnect, and a requested release is retried until a complete frame reaches the wire so a momentarily full serial buffer cannot erase the state transition. Other writes never block the control loop. If the serial buffer is full, relative motion and wheel steps are dropped, but the newest keyboard report and button state are held (at most one of each kind) and written ahead of any later frame, by the next keepalive at the latest. A release all discards what is held. After a write error nothing held is replayed, and the device is reopened on the next send. It reads the line without blocking every 250 ms and whenever the observation is requested; noise and partial frames wait in a small buffer, and a read error reopens the device. Closing or losing the link invalidates the old status. An absolute pointer report is forwarded only while a fresh firmware 1.1-or-newer status carries the absolute-pointer flag; otherwise it is dropped instead of trusting a boot-time guess or a stale status. If a held absolute button outlives that evidence, the hub uses the positionless `release all` rather than trusting a stale position.
- **Browser.** Sums mouse motion and sends it at most every 8 ms (125 Hz, a USB mouse's report rate), split into steps of at most ±127 so a fast flick is not cut short by the report's range. Button and wheel events go at once, after any motion that preceded them. This keeps the serial line from filling up, so moves are rarely dropped. In absolute pointer mode the position under the browser's cursor is sent instead, also at most every 8 ms.
- **Pico.** Releases every key and button at start-up and whenever it has seen no valid frame for one second while something is held. A key held on purpose, such as Delete during POST, stays down because the hub keeps sending keepalives. Absolute pointer buttons are released at the pointer's last position, so a release never moves it. A report USB refuses (target busy, asleep or not yet enumerated) is offered again every 100 ms until USB takes it or a newer report replaces it, so a release is not lost; relative movement and wheel steps in a refused report are dropped, not replayed. Sends a status frame every 500 ms, and at once (no more than every 50 ms) when a flag or the LEDs change.

The release rule is the safety property: a crashed hub, a pulled cable or a closed browser tab cannot leave a key held on the target.

## Absolute pointer

`boot.py` adds a second pointer, a tablet-style mouse with X and Y from 0 to 32767 (report ID 4), after the relative mouse. When the Pico reports it in fresh firmware 1.1 status, the console's Input settings offer **Absolute pointer** and the hub forwards positions: the cursor then follows the browser's over the video, without pointer lock, and a click on the video starts capture. Positions are taken over the picture itself, not the letterbox bars around it. Esc goes to the target in this mode; Ctrl+Alt+Shift+P ends capture. The gadget transport has no absolute pointer and ignores these messages.

Some firmware setup screens use only the boot-protocol mouse and will not move with it; relative mode keeps working there. If a target's firmware rejects the extra device, set `ABSOLUTE_POINTER = False` in `boot.py`.

## Wiring

| Hub | Pico |
|---|---|
| UART TX | GP1 (UART0 RX) |
| UART RX | GP0 (UART0 TX), status frames |
| GND | GND |

The Pico's USB port goes to the target, which also powers it. Do not connect the hub's 5 V to the Pico's VBUS while it is plugged into the target. Without the RX wire, the hub can still send input frames toward the Pico, but it reports `no_status` and never `ready`; whether those frames affect the target remains unobserved.

## Not done

- Choosing the hub's UART and confirming its device name on the Orange Pi 4 Pro.
- Lock LEDs from the USB gadget transport (the gadget's keyboard output reports are not read).
