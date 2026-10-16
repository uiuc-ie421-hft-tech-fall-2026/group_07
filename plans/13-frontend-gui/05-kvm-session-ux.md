# GUI — KVM Session UX (Video + HID)

## Preserve from prototype

Current `web/app.js` already does:

- WHEP playback into `<video>`
- Pointer Lock relative mouse
- `hid_mappings.csv` → keycodes
- WS HID reports on **`/control`** (canonical; do not switch to `/ws` in MVP)
- Exit combo Ctrl+Alt+Shift+P
- Scroll sensitivity / invert

**Port these into `features/video` + `ws/hid` modules without behavior regressions.**

After USB profile changes, show “Reconnecting input…” and reopen `/control`.

## Session rules

1. Click video stage → enable capture; show “Capturing” on pill
2. While capturing, browser shortcuts (except exit combo) go to target
3. Side rail clicks pause capture (release pointer lock) so UI stays usable
4. Stream stall (no frames N seconds): banner “Video stalled — open BMC console / serial”
5. Optional **Focus mode** route: hides rail until `Esc` (with confirm if capturing)

## Dual video

- Primary: HDMI WHEP
- Secondary drawer: thermal MJPEG
- Layout toggle: picture-in-picture thermal corner vs split

## Latency / WG path

- Show estimated uplink (`eth`/`wwan`) and warn if wwan: “expect higher HID latency”
- Prefer key-down coalescing already present; document tuning constants in one config object

## Acceptance

- Parity checklist vs old UI for mouse/keyboard/power/upload
- New chrome does not steal keys while capturing
