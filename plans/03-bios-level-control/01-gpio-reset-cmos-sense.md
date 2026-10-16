# BIOS Control — Reset, CMOS Clear, Power-LED Sense

## Problem

Engineers need front-panel equivalents beyond a power toggle: hard reset stuck firmware, and CMOS clear for bad BIOS settings — without a truck roll. Clearing CMOS on a live system is dangerous; sensing power LED closes the loop.

## Approach

### Config expansion (`config/gpio_pinout.conf`)

```
POWER_PIN=17
RESET_PIN=27
CMOS_CLEAR_PIN=22
POWER_LED_PIN=23          # input
POWER_LED_ACTIVE_HIGH=1
CMOS_PULSE_MS=500
RESET_PULSE_MS=200
POWER_PRESS_MS=200
```

Update `load_gpio_config()` in `main.cpp` to parse all keys; keep backward compatibility with power-only configs.

### Hardware

- **Outputs (power, reset, CMOS):** opto-isolator → open-collector / MOSFET across front-panel header pins (same electrical model as existing power button)
- **Input (power LED):** opto or resistor divider into GPIO input; debounce in software (20–50ms samples)
- Document polarity per motherboard; ship photos in `docs/hardware/` (future)

### Software interlock

```
POST /api/auth/confirm {action:cmos_clear} → token
POST /api/cmos-clear {confirm_token}:
  if power_led_on → 409
  if power_led_unknown → 409
  pulse CMOS; audit
```

Do **not** rely on BMC alone for GPIO CMOS interlock — LED sense is local.

### API

| Method | Path | Notes |
|---|---|---|
| empty `/api/power` | Legacy GPIO pulse | Keep |
| JSON `POST /api/power` | See API-CATALOG matrix | on/off need state |
| `POST /api/reset` | Reset pulse | |
| `POST /api/cmos-clear` | `{confirm_token}` | admin |
| `GET /api/power/state` | LED and/or BMC | |

### UI

- Power button menu: Power / Reset / CMOS Clear (CMOS behind confirm dialog)
- Status pill: On / Off / Unknown from LED

### Acceptance

- Reset recovers a hung POST without power loss of PSU
- CMOS clear refused while LED on; succeeds when off
- Incorrect pin config fails safe (no continuous drive of reset line)
