# USB Gadget — Other Useful Emulations

Candidates beyond HID, mass storage, and NCM:

| Gadget | ConfigFS | Why care | Priority |
|---|---|---|---|
| **CDC-ACM serial** | `acm` | Extra console; scriptable | Medium |
| **MIDI / audio** | `uac*` / midi | Unlikely useful for recovery | Skip |
| **Printer** | `printer` | No | Skip |
| **UVC webcam** | `uvc` | Could fake a camera — not needed (we capture HDMI) | Skip |
| **HID vendor / raw** | custom report | Secure attention / ACPI keys / vendor hotkeys for BIOS | Research |
| **Keyboard LED / consumer control** | HID | Power/sleep keys | Low |
| **Multiple LUN CD-ROM + HDD** | mass_storage | Boot ISO + scratch disk without NBD | Medium |
| **USB Billboard / USB4** | — | N/A on Pi USB2 | Skip |

## Composite strategy

Keep a **profile switch** in software:

- `profile=kvm` — HID + MS (today)
- `profile=netboot` — HID + NCM (− MS during big transfers)
- `profile=full` — HID + NCM + MS (if endpoints allow)

Switching profiles requires UDC unbind/rebind (already implemented for LUN changes).

## Acceptance

- Documented profile switch API stub: `POST /api/usb/profile`
- At least one non-NCM addition prototyped (ACM or dual LUN) **or** explicitly deferred with reason
