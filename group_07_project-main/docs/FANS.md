# Fan control

The hub can tune the managed server's fans through its BMC: it watches the BMC's temperature sensors and works out, for each fan zone, the lowest duty that keeps every sensor in that zone at or below its target. It is part of the BMC sidecar (`services/kvm-bmc/fans.py`) and appears on the console's BMC tab.

Nothing here has run against a real BMC yet. Start in **Advise only**, compare what it recommends with what the BMC does, and only then hand it the fans.

## Modes

| Mode | What happens |
|---|---|
| BMC decides | The BMC's own fan mode is in charge. The hub computes recommendations but records no decisions. |
| Advise only (default) | The hub shows what it would set for each zone, and why, and logs "Would set" decisions. Nothing is written to the BMC. |
| Hub controls | The hub switches the BMC to its full fan mode (saving the previous mode) and sets each zone's duty. Requires `FAN_CONTROL=1` in `/etc/kvm/bmc.conf` and an admin, and the console asks for confirmation. |

Profiles shift every target and set the lowest duty the hub will use: **quiet** (+5 °C, floor 20 %), **balanced** (floor 30 %), **cool** (−8 °C, floor 40 %). `FAN_MIN_DUTY` in `bmc.conf` is an absolute floor under all of them.

## How a duty is chosen

Each temperature sensor is put in a class by name (CPU, VRM, DIMM, PCH, disk, PCIe, peripheral, system; unrecognised sensors count as system). Each class has a target and a limit; when the BMC publishes a sensor's upper critical threshold, the limit is kept at least 5 °C below it and the target 10 °C below the limit.

| Class | Target | Limit |
|---|---|---|
| CPU | 70 °C | 85 °C |
| VRM | 80 °C | 100 °C |
| DIMM | 60 °C | 80 °C |
| PCH | 65 °C | 85 °C |
| Disk / NVMe | 45 °C | 60 °C |
| PCIe card | 70 °C | 85 °C |
| Peripheral | 55 °C | 75 °C |
| System / inlet | 45 °C | 60 °C |

`FAN_ZONES` says which classes drive which zone (default `0=cpu,vrm,dimm,pch,system;1=peripheral,disk,pcie,system`, matching Supermicro's CPU and peripheral zones). Every telemetry poll, each zone's controller takes the sensor closest to (or furthest past) its target and runs a proportional-integral step: the integral term learns the duty the zone needs at steady state, the proportional term reacts to the current overshoot. The duty moves at most 10 % per poll, never below the floor, and changes under 3 % are not written, so the fans do not hunt.

The Overview line estimates fan power from the recommended duties with the cube law (half speed is about an eighth of the power).

## Protections

- **Full speed first.** A sensor at or over its limit, a temperature sensor the BMC reports critical, or a fan the BMC reports critical (failed or stalled) sends the affected zones (or, for a fan, every zone) to 100 % before anything else is considered. Afterwards the duty comes down 10 % per poll.
- **No sensor, no guessing.** A zone with no readable temperature sensor runs at 100 %. So does a zone with a temperature sensor that was reading and has stopped while the server is on (or its power state is unknown): what that sensor watched may be the hottest part, so the zone is not steered by the sensors that are left. This lasts until the sensor reads again or the server is powered off. A sensor that has gone for good, such as a pulled drive's, is accepted by changing the fan mode, which starts over with the sensors that read from then on. A sensor that has not read since the server was powered on, the sidecar started or the mode was changed is taken as not fitted.
- **Handing back.** The BMC's saved mode is restored when the mode leaves Hub controls, after three consecutive stale telemetry polls, when a fan command fails (the mode then drops to Advise only, with the fault shown), and when the sidecar stops. The state file (`/var/lib/kvm/fans/state.json`) records whether the hub holds the fans, so a sidecar that crashed hands them back when it starts again, and systemd runs `fans.py --restore` after `kvm-bmc` stops however it stopped. The file is synced to disk on every write; if it is still found empty or damaged (say after a power cut), the hub assumes it held the fans and hands them back in standard mode.

What this cannot cover: if the hub loses power or its link to the BMC while it holds the fans, the BMC keeps the last duty in full mode until something changes it. The floor (`FAN_MIN_DUTY`) is the only protection in that window, so keep it at a level the server survives under full load, and do not use **quiet** on a machine that runs near its limits.

## Unstable fan speeds

Quiet, slow fans (Noctua and similar) can run below a Supermicro BMC's default lower fan thresholds. The BMC then treats them as failed, spins everything to full, they recover, and the cycle repeats every few seconds. The controller watches each fan for ten minutes; four or more jumps between low and full speed (or between critical and OK) produce a warning on the BMC tab with the `ipmitool sensor thresh <fan> lower …` command to lower that fan's thresholds below its slowest normal speed. The hub does not change thresholds itself.

## Backends

| `FAN_BACKEND` | Writes |
|---|---|
| `auto` (default) | The hub's shared BMC drivers in `services/kvm-mcp` detect the board once and use its own commands: Supermicro X9 `raw 0x30 0x91 0x5A 0x03 <zone> <0-255>`, Supermicro X10 to X12 `raw 0x30 0x70 0x66 0x01 <zone> <duty>`, Dell iDRAC 7/8 `raw 0x30 0x30` (one zone, 0). A `FAN_ZONES` zone the board does not have rides on its first zone, which takes the higher of the two duties, so a Dell still cools the disks that the default zone 1 watches. A failed detection is retried after 30 s, not on every poll. Fan mode is read and set with `0x30 0x45` on Supermicro; the iDRAC cannot report its mode, so the controller treats it as automatic. `FAN_DRIVER` (auto, supermicro-x9, supermicro, dell) skips detection. A BMC with no known fan commands (generic IPMI, Redfish only, iDRAC 9 firmware 3.30+) is refused, and the controller stays in advise mode. |
| `supermicro-ipmi` | `ipmitool -I lanplus` over the BMC network: `raw 0x30 0x45 0x00/0x01` to read and set the fan mode, `raw 0x30 0x70 0x66 0x01 <zone> <duty>` to set a zone. Supermicro X10 to X12 only (including the X10DRU-i+); X9 boards take a different duty command, which `auto` has. The controller still cannot drive an X9: it reads temperatures only from the sidecar's Redfish snapshot, and X9 boards have no Redfish. The hub's X9 test board (firmware 3.19) also refuses the X9 duty write. |
| `dry-run` | Records what it would write; for trying the controller on a board whose commands are not confirmed. |

Both IPMI backends pass the password to `ipmitool` in its environment (`-E`), never on the command line.

The probe reads temperatures and fans from `Chassis/Sensors` or, on older BMCs such as Supermicro X10/X11 firmware, from `Chassis/Thermal`, including upper critical thresholds.

## API

| Call | Behaviour |
|---|---|
| `GET /api/bmc/fans` | Controller state: `mode`, `profile`, `control_enabled`, `engaged`, `bmc_mode`, `fault`, `override`, `min_duty`, `zones[{zone,label,duty,written,pressure,hottest,reason}]`, `fan_power_pct`, `warnings[]`, `decisions[]`. |
| `POST /api/bmc/fans` `{mode?, profile?}` | Change mode and/or profile. `mode:"auto"` needs an admin (403 otherwise) and `FAN_CONTROL=1` (the sidecar answers 403 `fan_control_disabled`). Audited as `fan_control` via `bmc`. |

`POST` needs the BMC to be verified (`KVM_BMC_VERIFIED=1`); otherwise the console answers 503 `bmc_unavailable`. `GET` goes to the sidecar either way, but the BMC tab shows fan control only on a verified BMC.

### Thermal policy

`/api/bmc/thermal-policy` is the controller's policy as a whole: mode, profile and per-class target overrides.

| Call | Behaviour |
|---|---|
| `GET /api/bmc/thermal-policy` | `mode`, `profile`, `modes`, `profiles` (offset and floor of each), `control_enabled`, `min_duty`, `fan_min_duty`, `zones[{zone,classes}]`, `classes[{class,default_target,target,overridden,effective_target,limit,min_target,max_target}]` and `safety` (the fixed protections above). `effective_target` is the class target after the profile's offset; a sensor whose BMC publishes an upper critical threshold may get a lower one. |
| `POST /api/bmc/thermal-policy` `{mode?, profile?, targets?}` | `targets` maps a sensor class (cpu, vrm, dimm, pch, disk, pcie, peripheral, system) to whole °C, or to `null` to go back to the built-in target; `"targets": null` drops every override. Overrides are base targets: the profile's offset still applies. Answers the new policy. Audited as `thermal_policy` via `bmc`. |

The class **limits never change**, nor do the protections: a sensor at its limit, a critical sensor or a failed fan still sends the zones to 100 %, and stale telemetry still hands the fans back. A target must lie between 30 °C and 10 °C under its class limit (`400 target_out_of_range`). Who may change what:

- A viewer reads only.
- An operator may change the mode between `bmc` and `advise`, pick any profile (as with `/api/bmc/fans`), lower a class target, or put targets back to their defaults.
- Only an admin may switch to `auto` (kvm-web answers `403 forbidden` and audits `denied`) or raise a target above its built-in value, which runs that class hotter (the sidecar answers `403 admin_required`). kvm-web tells the sidecar whether the session is an admin; the sidecar holds the built-in targets, so it decides what loosens cooling.
- `POST` needs `KVM_BMC_VERIFIED=1`, as for `/api/bmc/fans`; `auto` still needs `FAN_CONTROL=1`.

The whole request is checked before anything changes, so a refused target leaves the mode and profile as they were. Overrides are kept in the state file with the mode and profile; an override outside today's bounds is dropped when the file is read.

## Trying it on the server

1. Probe the BMC (`python3 services/kvm-bmc/probe.py --snapshot`) and check that the temperatures and fans you expect are listed.
2. Leave `FAN_CONTROL=0`, open the BMC tab, and watch the Advise only recommendations under idle and load. Fix `FAN_ZONES` if a zone is driven by the wrong sensors.
3. Confirm the IPMI commands by hand: `ipmitool -I lanplus -H <bmc> -U <user> -E raw 0x30 0x45 0x00` should print the current mode.
4. Set `FAN_CONTROL=1`, restart `kvm-bmc`, and switch to Hub controls while watching temperatures. Switch back to BMC decides and check the BMC's own mode is restored.
