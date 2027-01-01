# Fan control

The hub can tune the managed server's fans through its BMC: it watches the BMC's temperature sensors and works out, for each fan zone, the lowest duty that keeps every sensor in that zone at or below its target. It is part of the BMC sidecar (`services/kvm-bmc/fans.py`) and appears on the console's BMC tab.

Nothing here has run against a real BMC yet. It has run end to end on fakes: auto mode on a simulated X10DRU (Redfish `Chassis/Thermal` temperatures and the X10 IPMI fan commands, `tests/test_bmc_fans_e2e.py`) and advice from IPMI sensors on a simulated X9. Start in **Advise only**, compare what it recommends with what the BMC does, and only then hand it the fans.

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
- **Handing back.** The BMC's saved mode is restored when the mode leaves Hub controls, after three consecutive stale telemetry polls (a poll that hangs or runs long counts too: once the last good sample is older than two poll intervals, or 5 s if longer, each further interval is a stale step, and control resumes with the next good poll), when a fan command fails (the mode then drops to Advise only, with the fault shown), and when the sidecar stops. The state file (`/var/lib/kvm/fans/state.json`) records whether the hub holds the fans, the mode observed before takeover and identity evidence for that BMC, so a sidecar that crashed hands them back when it starts again, and systemd runs `fans.py --restore` after `kvm-bmc` stops however it stopped. The file is synced to disk on every write, including the intent recorded before takeover. Hand-back is complete only when a mode readback matches the saved mode; a failed write or readback leaves a visible unresolved fault and suppresses further duty writes until the readback succeeds. If the file is empty or damaged (say after a power cut), the original mode is unknown and the hub does not guess standard mode or write anything. If the restarted configuration names a different BMC, the recovered hand-back is not attempted there.

What this cannot cover: if the hub loses power or its link to the BMC while it holds the fans, the BMC keeps the last duty in full mode until something changes it. The floor (`FAN_MIN_DUTY`) is the only protection in that window, so keep it at a level the server survives under full load, and do not use **quiet** on a machine that runs near its limits.

## Control evidence and operator messages

The BMC tab shows the evidence behind the control headline before the zone rows. It is deliberately more cautious than a single “working/failed” indicator:

| Row | Meaning |
|---|---|
| Selected sidecar | The configured BMC address plus the telemetry protocol and fan backend in use, with the **last good sample** and its age. A stale or absent sample is not fresh control input. |
| Controller owner | `Hub — closed loop active` only when hub ownership is supported by matching full-mode readback **and** the last control step used fresh telemetry. `Hub — control input stale` means ownership evidence exists but no new closed-loop duty is being written. `BMC — hand-back confirmed` means the requested hand-back mode read back correctly. `Unknown` means control is suppressed until matching evidence arrives. |
| Ownership record | The host/backend/driver and, where the BMC reports them, board/manufacturer/serial/GUID evidence attached to hub ownership or recovery. A record that contradicts the selected target blocks writes; a missing record means the hub is not holding a takeover or unresolved recovery. |
| Restore | `pending` is a requested or attempted hand-back, not a completed one. `confirmed` appears only after fresh mode readback matches the restore target. If readback fails or reads another mode, pending/unknown stays visible. |
| Mode readback | The latest successful mode observation and when it was read, separately from the last mode confirmed after a requested write. Confirmation evidence is bound to the sidecar target; after a target swap the former target's success is shown as non-current evidence, not as success here. |

Zone rows use three different verbs on purpose. `Loop target` means the closed loop is active for that control step. `Would set` is a hub recommendation (including auto mode while control is suppressed or its input is stale). `Suggests` is advice while the BMC owns control. `zones[].written` / “Last duty command sent” is only the last raw fan-duty command acknowledged by the command channel; it is not a measured fan duty, not proof the BMC accepted it as closed-loop ownership, and never by itself proof of a hand-back. Fan RPM remains the measurement.

Refusals are explicit: `409 fan_restore_unconfirmed` means a previous hand-back has no matching readback, and `409 fan_ownership_uncertain` means the ownership record does not match this sidecar target. In either case the hub suppresses automatic control rather than writing first and asking later. This is independent of `409 fan_duty_unsupported`, which means the board does not accept the hub's duty command at all.

### Sidecar evidence limitations

- The sidecar manages exactly the one BMC named in its `bmc.conf`. The fan controller is not following the server selected elsewhere in the console or by the agent.
- Telemetry polling and fan-mode/duty writes can use different protocols against that same configured BMC. A fresh Redfish or IPMI sensor sample proves only that the controller's input was fresh; it says nothing by itself about whether a fan write succeeded.
- Hardware identity evidence is best-effort. GUID/serial/board evidence is stronger than a management address; when those fields are unavailable a host/backend binding is weaker, and a backend driver name alone is not portable identity evidence after a restart. Captured target evidence is timestamped and is not a continuous hardware inventory watch.
- Fan mode is read around takeover and hand-back, not re-read on every telemetry poll. Temperature/RPM freshness and mode-ownership freshness are therefore different evidence with different timestamps.
- The readback timestamps are the boundary of knowledge. Another tool or operator can always change the BMC after the last observation; the UI therefore says what was confirmed **when**, not that the state can never change.
- Damaged or contradictory state is unresolved evidence, not permission to guess a standard mode or touch a replacement BMC.

### Independent cooling fallback

While the sidecar is alive, its independent protections do not depend on the tuning loop: critical sensors, sensor loss and failed fans command 100 %, stale telemetry hands back after three consecutive stale control inputs, and sidecar shutdown/restart attempts the recorded hand-back. Once hand-back is confirmed, the BMC's own fan mode is again the independent cooling controller.

There is no independent hub fallback after the hub or its BMC link disappears in the middle of hub ownership. The last raw duty can persist in the BMC's full mode until the BMC, another operator, or a recovered sidecar changes it. Treat `FAN_MIN_DUTY` as the only configured cooling floor in that window, keep the BMC's own fan thresholds appropriate for the installed fans, and check the BMC directly whenever the UI reports an unconfirmed hand-back or uncertain ownership. Never interpret an acknowledged raw duty write as a fallback or as proof that closed-loop control continued.

## Unstable fan speeds

Quiet, slow fans (Noctua and similar) can run below a Supermicro BMC's default lower fan thresholds. The BMC then treats them as failed, spins everything to full, they recover, and the cycle repeats every few seconds. The controller watches each fan for ten minutes; four or more jumps between low and full speed (or between critical and OK) produce a warning on the BMC tab with the `ipmitool sensor thresh <fan> lower …` command to lower that fan's thresholds below its slowest normal speed. The hub does not change thresholds itself.

## Backends

| `FAN_BACKEND` | Writes |
|---|---|
| `auto` (default) | The hub's shared BMC drivers in `services/kvm-mcp` detect the board once and use its own commands where closed-loop ownership is allowed: Supermicro X9 `raw 0x30 0x91 0x5A 0x03 <zone> <0-255>` and Supermicro X10 to X12 `raw 0x30 0x70 0x66 0x01 <zone> <duty>`. Dell iDRAC 7/8 commands (`raw 0x30 0x30`, one zone) are recognized, but the iDRAC cannot report its mode, so closed-loop Hub controls is refused rather than treating the unknown mode as automatic. A `FAN_ZONES` zone the board does not have rides on its first zone, which takes the higher of the two duties. A failed detection is retried after 30 s, not on every poll. Fan mode is read and set with `0x30 0x45` on Supermicro. `FAN_DRIVER` (auto, supermicro-x9, supermicro, dell) skips detection. A BMC with no known fan commands (generic IPMI, Redfish only, iDRAC 9 firmware 3.30+) is refused, and the controller stays in advise mode. |
| `supermicro-ipmi` | `ipmitool -I lanplus` over the BMC network: `raw 0x30 0x45 0x00/0x01` to read and set the fan mode, `raw 0x30 0x70 0x66 0x01 <zone> <duty>` to set a zone. Supermicro X10 to X12 only (including the X10DRU-i+); X9 boards take a different duty command, which `auto` has. |
| `dry-run` | Records what it would write; for trying the controller on a board whose commands are not confirmed. |

Both IPMI backends pass the password to `ipmitool` in its environment (`-E`), never on the command line.

**Auto mode is refused where ownership cannot be evidenced or the duty write is unknown or refused.** Switching to Hub controls first asks the `auto` backend whether this BMC takes fan mode and duty writes and whether its current mode can be read. A board whose driver has no fan commands, a BMC detection could not identify, one whose fan mode is unreadable (including Dell iDRAC), or one that has already refused a duty write is refused with `409 fan_duty_unsupported` and the reason in `detail`; nothing is written. The X9's duty command is not known to fail until it is tried: the first try on a board that refuses it (the hub's X9 test board, firmware 3.19, answers `0x82`) hands the fans back and drops to advise mode, and later tries are refused up front until the sidecar restarts.

## Where the temperatures come from

The controller reads whatever the sidecar polls:

- **Redfish** (`PREFER=redfish`, the default): `Chassis/Sensors` or, on older BMCs such as Supermicro X10/X11 firmware, `Chassis/Thermal`, including upper critical thresholds. Health `Critical` counts as critical.
- **IPMI** (`PREFER=ipmi`, for boards without Redfish such as the X9): the SDR (`ipmitool sdr elist full`) on every poll, which is quick but has no thresholds. The slow `ipmitool sensor` listing, which has them, runs at the second poll and then hourly (every ten minutes after a failure), and its upper critical thresholds are added to the SDR readings by sensor name. IPMI's `critical` and `non-recoverable` statuses count as critical. Sensors reading `No Reading` are skipped; a zone with none left runs at 100 %.

Every temperature and fan the BMC lists reaches the controller, whatever its row, up to 256 of them (with up to 64 sensors of other kinds beside them). Over Redfish `Chassis/Sensors`, at most 320 members are fetched; a member past the first 64 of other kinds is not fetched again until the sidecar restarts. If anything is left out by the bound, the BMC tab shows a warning, the decision log records it and the sidecar logs it.

So an IPMI-only board gets full advice: duties, the 100 % rules and the tuning history. Whether the hub may also write depends on the duty command, above.

## Tuning: suggestions an admin approves

The controller keeps six hours of history, one sample every 30 s: for each sensor class the hottest reading against its target and limit, for each zone the duty, the duty written, which class drove it and the fans' average speed (FAN1–FANn count for zone 0, FANA–FAND for zone 1), and whether anything forced full speed. It also keeps a list of incidents: a sensor at its limit, a critical sensor, stale telemetry, a failed command or hand-back.

`services/kvm-bmc/tuning.py` reads the samples since the policy last changed (at least 20, about ten minutes) and suggests one step. It is rule-based and deterministic:

| Rule | When | Suggests | Cooling |
|---|---|---|---|
| Cooler | A class reached its limit, or sat over its target 20 % of the time within 5 °C of its limit | That class's target 5 °C lower (back to the built-in one first if it had been raised), never under 30 °C | Tighter |
| Undo | A class whose target was lowered earlier keeps a zone 10 % over its floor at least half the time, while its hottest reading stays 10 °C under the built-in target | That target 5 °C back up, never past the built-in one | Looser |
| Quieter | Every class stays 10 °C under its target as the next quieter profile would set it, and every zone sits at its floor 90 % of the time | The next quieter profile (cool → balanced → quiet), whose lower floor lowers the duty | Looser |

A critical sensor or failed fan is reported as a hardware matter, not a tuning reason. `FAN_MIN_DUTY` holding the fans at the floor is reported too, because a quieter profile would not lower them. The policy has no hysteresis or step-size settings, so tuning does not touch them; limits, the 100 % rules and the hand-back rules never change.

How a suggestion becomes a change (`services/kvm-hub/thermal_tuning.py`):

1. **Off by default.** An admin allows tuning proposals on the BMC tab (Fan control → Tuning suggestion) or with `PUT /hub/api/thermal/mode`.
2. **Suggest.** Anyone can read the suggestion. The hosted agent reads it with `suggest_thermal_tuning` and explains it in chat. The suggestion names the server it is for (`machine`, see below).
3. **Propose.** An operator (Propose for approval) or the agent (`propose_thermal_tuning`, with its explanation as `note`) stores it as a plan for the server the sidecar watches, and the proposal shows that server. The plan appears on the Hub page as a `[fans]` conversation, waiting for approval. A newer plan replaces a waiting one; a plan nobody decides within four hours expires; a hub restart drops a waiting plan.
4. **Approve.** The call is `apply_thermal_plan`, which needs access=full, so only an admin can approve, whether the plan tightens or loosens cooling.
5. **Apply.** The hub checks that the sidecar still reports the server the plan was made for and that the policy has not changed since, then posts the change to the sidecar's `/thermal-policy` with `admin: true`. The sidecar checks the targets against its bounds again.
6. **Check.** After 30 minutes the hub asks the sidecar whether every sensor stayed under its limit, with nothing forced to full speed and no hand-back since the change. In bounds: **verified**. Too few samples (telemetry missing): **unverified**; press Verify again later. Out of bounds: if the plan loosened cooling, the hub puts the previous policy back at once (**reverted**, with an alert), because that only tightens cooling again; a plan that tightened cooling stays, with an alert (**out_of_bounds**).
7. **Roll back.** A rollback of an applied plan is a new plan back to the earlier values, approved the same way.

The timeline from proposal to recheck, with the failure edges (FAN05):

- If the reply to the apply is lost (a timeout or a dropped connection), the hub reads the policy back. A match continues as usual. Otherwise the plan stays **settling** with its outcome marked unknown and an alert, because the change may still land: at the check the hub reads the policy again, ends the plan as **apply_failed** if nothing changed, and otherwise checks it (and reverts a loosening change) as above. A refusal from the sidecar is still **apply_failed** at once.
- A plan nobody decides within four hours expires; applying it afterwards is refused. A hub restart keeps a settling plan — the recheck survives the restart across the interval — but drops one still waiting for approval.
- The hub records what it is about to apply before it posts the change. If it restarts while applying, the plan comes back as **settling** with its outcome unknown and is resolved like a lost reply: the hub reads the live policy at the check and never sends the change again. A state file from before this record was kept has nothing to check against, so its plan reads **apply_failed**; read the policy on the BMC tab.
- The revert after a breach never overwrites an intervening owner edit: before posting, the hub reads the live policy and compares it with what the plan applied (in both directions — an added target counts as much as a changed one). Any difference means someone else owns the policy now, so the failed revert stays visible: the plan reads **out_of_bounds** with the reason, the audit records `thermal_revert` with `ok: false`, and an alert is raised.
- After a revert posts, the hub reads the policy back; a mismatch (including an unreadable sidecar) is the same visible failure, not a silent assumption.
- Missing telemetry never counts as a tune: too few samples in the recheck window reads **unverified** until the data returns, never verified or reverted.
- No tuning touches an unverified identity: a plan whose server the sidecar no longer watches is neither applied nor rechecked.

Manual acceptance of the tuning path stays in R12; nothing here is operator-approved on hardware.

The fan controller runs for the one server in the sidecar's `/etc/kvm/bmc.conf`, whatever server the console or the agent has selected. So each plan records the server it was made for, as `machine`: the BMC address, the hub's name for that address (from its targets) and what the BMC reports about its hardware (board, manufacturer, serial number, system GUID; read fresh from the sidecar's `GET /identity`). Two identities are the same server when they share a GUID or serial number and none of GUID, serial and board disagree; a new BMC address alone does not matter. If `bmc.conf` now names another server, the plan is not applied (**apply_failed**), its check is not run and nothing is reverted (**unverified**, with an alert), and it cannot be rolled back. While the server cannot be told (the sidecar is down, or the BMC briefly reports neither a GUID nor a serial number), the check waits and the hub tries again at its next poll. A BMC that reports neither a GUID nor a serial number cannot be told apart, so its suggestions still read but nothing is proposed. A tool call or `POST /hub/api/thermal/plans` that names a `server` is refused unless the sidecar watches that server.

Every step is in the hub's audit log (`thermal_tuning_mode`, `thermal_proposal`, `agent_approval`, `apply_thermal_plan`, `thermal_verify`, `thermal_revert`, `thermal_withdraw`), and kvm-mcp copies each record to the console's audit log. The hub talks to the sidecar on loopback (`KVM_BMC_SIDECAR_URL`, default `http://127.0.0.1:8002`), not through kvm-web, so `KVM_BMC_VERIFIED` does not gate it; a tuning plan never changes the mode, and auto mode still needs `FAN_CONTROL=1`. In advise mode a change shows in the advice only.

## API

| Call | Behaviour |
|---|---|
| `GET /api/bmc/fans` | Controller state: `mode`, `profile`, `control_enabled`, `engaged`, `bmc_mode`, `fault`, `override`, `min_duty`, `zones[{zone,label,duty,written,pressure,hottest,reason}]`, `fan_power_pct`, `warnings[]`, `decisions[]`, plus control evidence: `sidecar{host,protocol,backend,driver,last_good_sample_at,sample_age_s,stale,error}`, `controller_owner`, `closed_loop_active`, `control_suppressed`, `control_suppressed_reason`, `owner`, `owner_matches_target`, `ownership_blocked`, `target_identity`, `restore_pending`, `restore_target`, `restore_requested_at`, `restore_confirmed_at`, `observed_mode`, `observed_mode_at`, `last_confirmed_mode`, `last_confirmed_at`, `last_confirmed_owner` and `last_confirmed_current`. `zones[].written` is only the last duty command sent; use the ownership/readback fields, never that raw write alone, to decide whether closed-loop control or hand-back is evidenced. |
| `POST /api/bmc/fans` `{mode?, profile?}` | Change mode and/or profile, answering the same state. `mode:"auto"` needs an admin (403 otherwise) and `FAN_CONTROL=1` (the sidecar answers 403 `fan_control_disabled`). It is also refused with 409 `fan_restore_unconfirmed` while a hand-back lacks matching readback, 409 `fan_ownership_uncertain` when ownership evidence contradicts the selected target, or 409 `fan_duty_unsupported` where the BMC cannot take the duty writes. Audited as `fan_control` via `bmc`. |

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

The whole request is checked before anything changes, so a refused target (or a refused `auto`, `409 fan_duty_unsupported`) leaves the mode and profile as they were. Overrides are kept in the state file with the mode and profile; an override outside today's bounds is dropped when the file is read.

### Tuning

| Call | Behaviour |
|---|---|
| sidecar `GET /thermal-tuning[?since=<unix s>]` | Loopback only. `policy` (as above, plus `targets` and `policy_at`), `history` (`interval_s`, `points`, `from`, `to`), `fault`, `engaged` and `proposal`: `status` (`change`, `no_change`, `not_enough_data`), `changes` (`profile` and/or `targets`), `loosens`, `reasons`, `warnings` and `summary` (per class `max`, `p95`, `target`, `limit`, `headroom`, `over_target_pct`, `at_limit`; per zone `duty_mean`, `at_floor_pct`, `at_full_pct`, `working_pct`, `rpm_mean`, `driver`). With `since`, also `check`: `status` (`in_bounds`, `out_of_bounds`, `not_enough_data`), `problems`, `incidents`. |
| `GET /hub/api/thermal` | Tuning mode, plans (newest first), `approval_ttl_s`, `settle_s`. Any signed-in role. |
| sidecar `GET /identity` | Loopback only. Which server the sidecar watches: `host` (from `bmc.conf`), `protocol`, `observed_at`, and from the BMC's inventory (IPMI `mc info`, `mc guid`, `fru print 0`; Redfish service root, system and chassis) `board`, `manufacturer`, `serial`, `guid`. Placeholder values such as `0123456789` read as none. `503 identity_unavailable` when the BMC does not answer. |
| `GET /hub/api/thermal/suggest` | The sidecar's suggestion, policy and history, and `machine` (the server they are for) or `machine_error`. Any signed-in role. |
| `PUT /hub/api/thermal/mode` `{enabled}` | Admin. |
| `POST /hub/api/thermal/plans` `{note?, server?}` | Operator. Stores the suggestion and puts it up for approval; `409` while tuning is off, when there is nothing to change, when the server cannot be told, or when `server` is not the sidecar's. |
| `GET /hub/api/thermal/plans/<id>` | A plan with its approval, apply and verification. |
| `POST /hub/api/thermal/plans/<id>/verify`, `/rollback`, `/cancel` | Operator. Check now; propose a rollback; withdraw a waiting plan. |

MCP tools (kvm-mcp, served by kvm-hub's `/mcp` and to the hosted agent): `suggest_thermal_tuning` (read), `propose_thermal_tuning` (read; it only opens an approval), `apply_thermal_plan` (full; refuses unapproved plans and plans made for another server). The first two take an optional `server` and refuse unless the sidecar watches it.

## Trying it on the server

1. Probe the BMC (`python3 services/kvm-bmc/probe.py --snapshot`) and check that the temperatures and fans you expect are listed.
2. Leave `FAN_CONTROL=0`, open the BMC tab, and watch the Advise only recommendations under idle and load. Fix `FAN_ZONES` if a zone is driven by the wrong sensors.
3. Confirm the IPMI commands by hand: `ipmitool -I lanplus -H <bmc> -U <user> -E raw 0x30 0x45 0x00` should print the current mode.
4. Set `FAN_CONTROL=1`, restart `kvm-bmc`, and switch to Hub controls while watching temperatures. Switch back to BMC decides and check the BMC's own mode is restored.
5. With the hub in control for an hour or more, open Tuning suggestion on the BMC tab. Allow tuning proposals (admin), propose the suggestion, approve it on the Hub page, and look at the plan's check 30 minutes later (`GET /hub/api/thermal`).
