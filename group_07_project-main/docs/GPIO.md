# GPIO power / reset / CMOS (Feature 3 / M2)

Contracts: `plans/API-CATALOG.md`, `plans/03-bios-level-control/`.

## Config (`config/gpio_pinout.conf`)

| Key | Meaning |
|-----|---------|
| `GPIO_BACKEND` | `pinctrl` (Raspberry Pi default) or `chardev` (Linux GPIO character device) |
| `GPIO_CHIP` | Character device path, for example `/dev/gpiochip0`; used with `chardev` |
| `POWER_PIN` | ATX power-button opto (required; default 17) |
| `RESET_PIN` | Reset button opto (−1 = disabled) |
| `CMOS_CLEAR_PIN` | CMOS clear opto (−1 = disabled) |
| `POWER_LED_PIN` | Power-LED sense input (−1 = state always `unknown`) |
| `POWER_LED_ACTIVE_HIGH` | `1` if LED GPIO reads high when powered on |
| `POWER_PRESS_MS` / `RESET_PULSE_MS` / `CMOS_PULSE_MS` | Pulse widths |

Idle outputs are driven **high** (button released). Pulses drive **low** then release.
With `chardev`, each configured output is requested at startup with an initial
high value and held by the process. `POWER_PIN`, `RESET_PIN`, `CMOS_CLEAR_PIN`
and `POWER_LED_PIN` are **line offsets on the selected chip**. Verify the
Orange Pi's chip, offsets, voltage and optocoupler polarity against the actual
wiring before enabling a pin. The service needs permission to open the chip.
Do not reuse Raspberry Pi BCM numbers as Orange Pi line offsets.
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

### Actions run off the event loop

Pulses, the power-cycle settle (2 s), USB image mount and eject (about 1.5 s of gadget rebinding) and the LED reads that guard on/off/cycle/CMOS clear run on a worker thread (`src/deferred.cpp`). The HTTP reply is sent when the action finishes, but keyboard, mouse, the input emulator's keepalive and status polls keep being served meanwhile. Only one such action runs at a time: another one while it runs gets **409** `{"error":"busy","running":"power cycle"}` and nothing is actuated. `GET /api/agent/observation` reports the running one as `action_in_progress` (`null` when idle), and the Overview shows it on the Power row. The action still completes and is audited if the browser disconnects. On shutdown kvm-web waits up to 15 s for a running action so no pin is left driven low.

`GET /api/power/state` and the observation share one LED reading. While anyone has asked in the last 10 s, a background thread refreshes it every second; otherwise the first request samples inline.

Sign-in password verification (Argon2) also runs on worker threads, at most two at a time; a third concurrent sign-in gets **503** `busy` with `Retry-After: 1`.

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
