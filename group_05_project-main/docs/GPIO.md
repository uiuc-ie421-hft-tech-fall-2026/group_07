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
Every attempted pulse also attempts release after setup, drive-low, or wait errors.
A failed release is retried once with output-high; the pulse still reports failure
and the journal records whether idle-high could be restored. Software cannot
guarantee release if the process is killed or power is lost; verify the electrical
idle state and failure behavior on the board before relying on it.

## APIs (auth required)

| Call | Behavior |
|------|----------|
| empty `/api/power` | Legacy GPIO pulse → `{"status":"triggered"}` |
| `POST /api/power` `{action,via?}` | `pulse` / `on` / `off` / `cycle` over GPIO. `via=bmc` forwards `on` / `off` / `force_off` / `cycle` / `reset` to the BMC sidecar when `KVM_BMC_VERIFIED=1`, else 503. `auto` always uses GPIO. |
| `GET /api/power/state` | `{state,source}` from LED samples |
| `POST /api/reset` | Reset pulse |
| `POST /api/auth/confirm` `{action:"cmos_clear"}` | one-time `confirm_token` (admin) |
| `POST /api/cmos-clear` `{confirm_token}` | admin; **409** if LED on or unknown |

## Smoke test (on Pi, logged in)

```bash
# Use your configured credentials to sign in over HTTPS and save a cookie jar.
# These calls actuate hardware: run only when connected to a suitable test target.
CK=/tmp/kvm.ck
BASE=https://kvm.lab

curl -s -b $CK $BASE/api/power/state
curl -s -b $CK -X POST $BASE/api/reset
curl -s -b $CK -H 'Content-Type: application/json' \
  -d '{"action":"cmos_clear"}' $BASE/api/auth/confirm
# use token from previous response — never commit tokens
curl -s -b $CK -H 'Content-Type: application/json' \
  -d '{"confirm_token":"<TOKEN>"}' $BASE/api/cmos-clear
```

## Deferred

- Full hardware photos in `docs/hardware/`

The Control tab in the console drives these APIs with a confirmation dialog for every action and a typed confirmation for CMOS clear; see `docs/CONSOLE.md`.
