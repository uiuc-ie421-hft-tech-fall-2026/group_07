# BIOS-Level Control — Implementation Guide

## Goal

Extend GPIO beyond power short-press: reset pulse, CMOS clear with LED-sense interlock, power-state input. Document opto hardware. Stretch drive control deferred to own doc.

**MVP:** M2 in [SEMESTER-MVP.md](../SEMESTER-MVP.md).

## Baseline code to change

| File | Change |
|---|---|
| `config/gpio_pinout.conf` | New keys |
| `src/main.cpp` `load_gpio_config()` | Parse new keys; init pins |
| `src/main.cpp` `/api/power` | Keep **legacy empty-body pulse**; add JSON body dispatcher per [API-CATALOG.md](../API-CATALOG.md) |
| New handlers | `/api/reset`, `/api/cmos-clear`, `/api/power/state` |
| Feature 13 | Control tab UI |

## Pin API helpers

Centralize `pinctrl`/libgpiod so CMOS/reset/power share debounce and logging.

## Power semantics (GPIO honesty)

GPIO pulse **toggles** ATX; it is not a true idempotent on/off.

- Legacy empty body → always `pulse` (compat with current `app.js`)
- JSON `on`/`off` **requires** known state from LED and/or BMC; else `409 state_unknown`
- Prefer `via=bmc` for true on/off when BMC available

## Interlock + confirm

```
POST /api/auth/confirm { "action": "cmos_clear" } → confirm_token
POST /api/cmos-clear { "confirm_token" }   # admin role
  samples = 5× POWER_LED_PIN over 100ms
  if powered_on → 409 { "error": "power_led_on" }
  if state unknown → 409 { "error": "power_state_unknown" }  # deny CMOS (safe default)
  gpio_pulse CMOS; audit
```

Typed UI phrase `CLEAR` is UX only; token is mandatory.

## Hardware bring-up checklist

1. Verify existing power opto
2. Add reset — scope pulse width
3. CMOS pads per motherboard manual
4. Calibrate LED sense on/off
5. Document in `docs/hardware/front-panel.md` when implementing

## GUI / Agent

- Power menu: Pulse / Cycle / Reset; on/off only if state known
- CMOS modal: confirm_token + type CLEAR; disabled if on/unknown
- Agent: CMOS after triage; never as `next_test`

## Test plan

| Case | Expect |
|---|---|
| Legacy empty `/api/power` | `triggered` pulse |
| Reset during hang | Cold reset |
| CMOS while on | 409 |
| CMOS while off + token | OK |
| LED unplugged | state unknown; CMOS denied |

## Stretch

`02-drive-control-stretch.md` — prefer wipe image over bay power.
