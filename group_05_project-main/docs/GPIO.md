# GPIO power / reset / CMOS (Feature 3 / M2)

Contracts: `plans/API-CATALOG.md`, `plans/03-bios-level-control/`.

## Config (`config/gpio_pinout.conf`)

| Key | Meaning |
|-----|---------|
| `POWER_PIN` | ATX power-button opto (required; default 17) |
| `RESET_PIN` | Reset button opto (−1 = disabled) |
| `CMOS_CLEAR_PIN` | CMOS clear opto (−1 = disabled) |
| `POWER_LED_PIN` | Power-LED sense input (−1 = state always `unknown`) |
| `POWER_LED_ACTIVE_HIGH` | `1` if LED GPIO reads high when powered on |
| `POWER_PRESS_MS` / `RESET_PULSE_MS` / `CMOS_PULSE_MS` | Pulse widths |

Idle outputs are driven **high** (button released). Pulses drive **low** then release.

## APIs (auth required)

| Call | Behavior |
|------|----------|
| empty `/api/power` | Legacy GPIO pulse → `{"status":"triggered"}` |
| `POST /api/power` `{action,via?}` | `pulse` / `on` / `off` / `cycle` (GPIO; `via=bmc` → 503 until BMC) |
| `GET /api/power/state` | `{state,source}` from LED samples |
| `POST /api/reset` | Reset pulse |
| `POST /api/auth/confirm` `{action:"cmos_clear"}` | one-time `confirm_token` (admin) |
| `POST /api/cmos-clear` `{confirm_token}` | admin; **409** if LED on or unknown |

## Smoke test (on Pi, logged in)

```bash
CK=/tmp/kvm.ck
curl -s -c $CK -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"changeme"}' http://127.0.0.1:8000/api/auth/login

curl -s -b $CK http://127.0.0.1:8000/api/power/state
curl -s -b $CK -X POST http://127.0.0.1:8000/api/reset
curl -s -b $CK -H 'Content-Type: application/json' \
  -d '{"action":"cmos_clear"}' http://127.0.0.1:8000/api/auth/confirm
# use token from previous response — never commit tokens
curl -s -b $CK -H 'Content-Type: application/json' \
  -d '{"confirm_token":"<TOKEN>"}' http://127.0.0.1:8000/api/cmos-clear
```

## Deferred

- Feature 13 Control-tab UI (power menu / CMOS modal)
- BMC `via=bmc` path (Feature 2)
- Full hardware photos in `docs/hardware/`
