# GPIO power / reset / CMOS (Feature 3 / M2)

Contracts: `plans/API-CATALOG.md`, `plans/03-bios-level-control/`.

## Configuration files and precedence

kvm-web chooses **one complete pinout** at startup:

1. `/etc/kvm/gpio_pinout.conf`, the locally managed override, when the path exists; or
2. `config/gpio_pinout.conf` under the current release's working directory, when the override is absent.

There is no merge. A present override wins wholesale, even when it disables every pin. This keeps a verified deployment mapping outside the release stream: upgrades, rollback and release pruning neither copy nor overwrite it. Conversely, a malformed override never falls back to packaged example or legacy lines. `KVM_GPIO_PINOUT_OVERRIDE` may point at a different override path for tests and nonstandard offline layouts; production uses `/etc/kvm/gpio_pinout.conf`.

The packaged file is only a default and ships with every pin disabled. Never commit or copy a real site's pin selection into Git. The local override is operator state; `install.sh` and `scripts/activate_release.sh` leave its contents alone and normalize an existing regular file to `root:root` mode `0600`.

### Strict format

The format is one `KEY=VALUE` per line. Blank lines and comments whose first non-space character is `#` are ignored. Inline comments are not part of the grammar. Keys are optional; an omitted pin is disabled, and `PIN=-1` is the explicit disabled form. Keys may appear at most once.

| Key | Meaning |
|-----|---------|
| `GPIO_BACKEND` | `auto` (default): `pinctrl` if that tool is on PATH, else `chardev`. `pinctrl`: the Raspberry Pi tool. `chardev`: the Linux GPIO character device, used on the Orange Pi hub. |
| `GPIO_CHIP` | Chip for bare line numbers with `chardev` (default `gpiochip0`) |
| `POWER_PIN` | ATX power-button opto (`-1` or omitted = not wired; there is no default pin) |
| `RESET_PIN` | Reset button opto (`-1` or omitted = disabled) |
| `CMOS_CLEAR_PIN` | CMOS clear opto (`-1` or omitted = disabled) |
| `POWER_LED_PIN` | Power-LED sense input (`-1` or omitted = state always `unknown`) |
| `POWER_LED_ACTIVE_HIGH` | `1`/`true` if LED GPIO reads high when powered on; `0`/`false` otherwise |
| `POWER_PRESS_MS` / `RESET_PULSE_MS` / `CMOS_PULSE_MS` | Whole pulse widths from 1 to 5000 ms |

A pin is written one of three ways:

| Form | Example | Means |
|---|---|---|
| Number | `23` | With `pinctrl`, BCM GPIO 23. With `chardev`, line 23 of `GPIO_CHIP`. |
| Chip and line | `gpiochip1:12` | Line 12 of `/dev/gpiochip1` (`chardev` only) |
| Line name | `PH9` | The line the kernel names `PH9`, on whichever chip has it (`chardev` only). The name must appear exactly once. |

The complete chosen file is parsed before any output is requested. Unknown keys, duplicate keys, empty or truncated values, malformed numbers, an unknown backend, a malformed chip reference, duplicate use of one electrical line, a named line that is missing or ambiguous, a numbered chip line that does not exist, and pin forms incompatible with the selected backend all reject the mapping. Rejection disables every GPIO control and sense input; the HTTP actions return `not_configured` and no example or fallback line is pulsed. This fail-closed behavior is deliberate: never "correct" a bad pinout by substituting another line.

### Migrating an existing site pinout

Older installs could only keep deployment wiring by editing `config/gpio_pinout.conf` inside the running checkout or release. Move those values only after the physical mapping has been verified, and only in an approved local service window:

1. Privately save the current effective file outside Git.
2. Create the override atomically. For example, copy the current effective file to `/etc/kvm/.gpio_pinout.conf.new`, remove comments or lines that do not belong to the verified mapping with a local editor, then:

   ```bash
   sudo chmod 0600 /etc/kvm/.gpio_pinout.conf.new
   sudo mv -T /etc/kvm/.gpio_pinout.conf.new /etc/kvm/gpio_pinout.conf
   ```

   Do not paste real pin numbers into shell history, tickets, commits or chat. The file needs no packaged example lines; omit every disabled pin or set it explicitly to `-1`.
3. Restart only `kvm-web` in the approved window and inspect its journal. The log must name `local override` as the GPIO config source and must not report a rejected mapping. A rejection leaves controls disabled, so fix the file and restart again rather than editing a release file.
4. Once the override is proven, remove deployment-specific values from old checkouts and obsolete release trees according to the site's backup policy. Keep the private backup outside Git.

### Upgrade and rollback behavior

- Activating, upgrading, pruning or rolling back a release does not create, copy, delete or rewrite `/etc/kvm/gpio_pinout.conf`. Between releases that understand the override, the same mapping therefore survives unchanged.
- Rollback to a release **older** than this mechanism is fail-closed unless that old release still contains its own historical local edits: the old software ignores `/etc/kvm/gpio_pinout.conf` and reads only the release's `config/gpio_pinout.conf`. An unmodified old package means every pin is disabled. Verify which behavior the rollback target has before relying on GPIO, and keep BMC/out-of-band recovery available.
- Rolling back between override-aware releases with different schemas is also fail-closed. If the persistent file uses a key the older parser does not know, that parser rejects the whole file and disables GPIO. Use only keys supported by every override-aware rollback target, or move the override aside before such a rollback.
- To remove the override, rename `/etc/kvm/gpio_pinout.conf` aside and restart `kvm-web` in an approved window. The packaged file then applies; with the shipped package that means disabled pins. If a checkout or old release still has local edits, those edits become effective again in software that reads the packaged path, so scrub them first when that is not intended.

Idle outputs are driven **high** (button released). Pulses drive **low** then release.
Every attempted pulse also attempts release after setup, drive-low, or wait errors.
A failed release is retried once (`pinctrl`: output-high again; `chardev`: the line
is requested again at the released level); the pulse still reports failure and the
journal records whether idle-high could be restored. Software cannot guarantee
release if the process is killed or power is lost; verify the electrical idle state
and failure behavior on the board before relying on it.

### Backends

- **`pinctrl`** runs the Raspberry Pi `pinctrl` tool for every change, as the single-board prototype did. It takes BCM numbers only.
- **`chardev`** uses the kernel's GPIO character device (uAPI v2, Linux 5.10 or later) directly, with no extra package. kvm-web requests each output once at startup with the released level already set, so the line never passes through low, and holds the request until it exits; the LED line is held as an input. Another program cannot take a held line. When kvm-web exits, the kernel frees the lines; what level a freed line keeps depends on the board's driver, so check it on the bench (restart kvm-web and reboot the hub with an LED on each output) before wiring a target.

### Finding the pins on the Orange Pi hub

1. Install the tools: `apt install gpiod`.
2. `gpioinfo` lists every chip and line with its kernel name and current user. Lines kvm-web holds show `"kvm-web"`.
3. Match the 40-pin header position from the board's pinout to a line name (for example `PH9`) or to a chip and offset, and put that in the config. Prefer names when the kernel provides them: they survive changes in chip numbering.
4. Verify chip, voltage, optocoupler polarity, and released electrical level on the actual Orange Pi wiring before enabling any output. Do not reuse Raspberry Pi BCM numbers as Orange Pi line offsets.
5. Restart kvm-web. Its log prints each pin as `name (gpiochipN:line)` and whether it is held.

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
