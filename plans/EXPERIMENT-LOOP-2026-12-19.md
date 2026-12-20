# The measurement experiment loop — design · 19 December 2026

Closes the core gap of [BIOS optimization](11-agentic-triage-bios/02-bios-optimization-agent.md):
step 4 of the original approach, the part that makes the feature *optimization* rather than static
profile comparison. Today nothing measures anything: a plan is applied and verified for correctness,
but never for effect. The acceptance criterion of the feature — *one documented improvement with
before/after numbers* — is unreachable without this loop.

## The idea in one paragraph

An **experiment** asks one question about one server: *does change-set X improve metric M under
workload W?* The hub answers it by booting the server into a controlled **benchmark image**,
running a defined workload in phases (idle settle → sustained load → recovery), capturing two
measurement channels over the same time windows — what the machine says about itself (in-band
benchmark results, posted back over verified HTTPS like the rescue collectors) and what the BMC
sees (temperatures, fan duties and RPM, power draw where the hardware exposes it) — then comparing
**baseline runs** (before the change) against **batch runs** (after it) with explicit noise
handling, and presenting per-metric verdicts a person uses for the keep/revert decision. Every
step that touches the machine goes through the existing approval machinery; nothing is automatic.

This is shared infrastructure, not a BIOS-only tool: the same measurement loop is what thermal
tuning (D4) needs to stop being rule-based guesswork, and what any future "did this change help?"
question needs. Fan tuning was the original example; BIOS settings are just another change-set.

## Why the pieces already mostly exist

| Needed | Already built |
|---|---|
| Controlled measurement OS | Alpine rescue: x86_64 target boots into RAM, no disk touched, collectors post JSON over verified HTTPS with a boot token (`rescue-inventory-report` pattern) |
| Power/boot orchestration | `power` and `set_boot_device` MCP tools, netboot menu with selectable default image, virtual media with one-time boot arm (proven live on the X10 2026-12-18) |
| BMC-side telemetry | `get_sensors` reads everything; the sidecar already keeps 30 s samples of per-class temperatures, zone duties and RPMs in any fan mode |
| Power measurement where it exists | IPMI analog PSU sensors and Redfish `LastPowerOutputWatts` are already parsed (psu.py) |
| Approval + audit | `AgentHost.open_proposal`, the bios plan states, `same_machine` identity binding from thermal_tuning |
| Change application | bios plans: Redfish pending-settings writes, X9 checklists, verify, rollback |

What does not exist: the workload definition, the in-band benchmark runner, the run records, the
comparison engine, and the orchestration state machine that ties them together. That is this work.

## Domain model

### Workload

A named, **versioned** definition: an ordered list of phases, each with a kind (`settle`, `load`,
`recovery`) and a duration, plus the load parameters (e.g. CPU workers, memory footprint).
Results are only ever compared within the same workload name **and version** — changing the load
silently invalidating every historical comparison is the classic benchmark trap.

First workload candidates (conservative, RAM-only, no disk, no network beyond the report):

- `cpu-burn/1`: settle 5 min → full-core integer/float load 10 min → recovery 5 min
- `mem-burn/1`: same shape, memory bandwidth/load instead
- `idle/1`: settle only — the baseline for idle power and acoustics

Durations are starting guesses to be validated against thermal time constants seen in real runs.

### Run

One execution of a workload on one machine. An immutable record once complete:

- machine identity (board, serial, system GUID — the `same_machine` binding thermal tuning uses)
- workload name+version, the phase windows as epoch ranges
- the in-band report: per-phase benchmark output (work units, throughput), posted from the image
- the telemetry series covering the window: per-class temperature vs target/limit, zone duty and
  RPM, power readings where exposed
- outcome: `completed`, `aborted` (with reason), or `invalid` (with reason)

A run is **invalid**, never silently partial, when: telemetry coverage of its windows falls below
a threshold; the machine identity differs from the experiment's; the workload version mismatches;
or the report never arrived / contradicts the boot. A thermal limit breach during a run does not
invalidate it — it *is* the measurement, and strong regression evidence.

### Experiment

One server, one question. States:

```
proposed → collecting-baseline → awaiting-change → collecting-batch → comparing
         → awaiting-decision → kept | reverted | inconclusive | abandoned
```

- The **change** is an ordinary bios plan (or thermal tuning plan) — the experiment references it
  and reuses its approval, apply, verify and rollback machinery rather than inventing a second one.
- `awaiting-change` is where a person (or approved automation later) applies the change-set; the
  experiment does not mutate anything itself.
- At least one baseline and one batch run per arm; two or more per arm when noise demands it. The
  comparison engine says whether more runs are needed (`inconclusive — noise floor too high`),
  which is a legitimate outcome, not a failure.

### Metrics and comparison

Per phase, per arm, per metric: median across runs, with run-to-run spread as the noise estimate.

- **fan %-at-load** (per zone) — the acoustic/power proxy, always available
- **temperature-at-load** (per sensor class, against target/limit pressure) — the safety envelope
- **throughput** — work done in the load phase; validates "same load" and catches a change that
  helps thermals by secretly slowing the machine
- **power draw** — only where the hardware exposes it; absent is normal, not an error
- **idle metrics** from the settle phase — the idle-power question from the acceptance criterion

Verdicts are **per metric**: improvement / regression / inconclusive / no-data, each with the
numbers. Never one opaque score — the person decides what trade-off is acceptable. A change that
cuts fan duty 15% at equal throughput and equal temperatures is an improvement; the engine says
so with the medians and spreads attached, and says when the spread is too wide to tell.

## Safety rules (hard constraints, same spirit as the rest of the hub)

1. **Nothing automatic.** Every boot, power action and change application is an approved proposal
   in the existing machinery. The experiment orchestrator prepares and requests; persons approve.
2. **Attended equipment only.** x9-lab is the first subject, per owner direction, coordinated in
   the GitHub issues. Never a production machine nobody is watching.
3. **Abort paths.** A run aborts when: telemetry goes stale mid-run, a thermal limit is breached
   beyond the workload's envelope, or the report deadline passes. Aborting a load run means
   stopping the load (the image idles) — power actions remain separately approved.
4. **POST-failure protection.** If the server does not come back after a change, that is a boot
   failure incident first (screen reading exists for this), not an experiment result; the rollback
   path is the bios plan's, approved the same way. True auto-revert is a later slice, gated on
   reliable boot-failure detection.
5. **Identity binding.** No run, comparison or apply across machines, exactly as thermal tuning.
6. **No disk writes on the target.** The benchmark image is RAM-only like the rescue.

## Slices

| ID | Scope | Depends on |
|---|---|---|
| EXP01 | Domain model + comparison engine: workload/run/experiment validation, metric extraction, noise-aware comparison, verdicts. Pure logic, offline-tested. | — |
| EXP02 | `rescue-bench` workload runner in the Alpine image + hub report ingestion, following the rescue-inventory-report pattern; offline-tested with the rescue harness. | EXP01 |
| EXP03 | Run orchestration: state machine driving boot-arming, power action proposals, telemetry window capture, report deadline, abort paths. Fake end-to-end. | EXP01, EXP02 |
| EXP04 | Experiment UI: propose, watch runs, per-metric verdicts, keep/revert decision. | EXP03 |
| EXP05 | Thermal tuning integration: tuning suggestions validated by measurement instead of rules alone. | EXP04 |
| EXP06 | x9-lab live validation, coordinated in the issues: no-op batches first (measurement variance study), then real ones. Dated acceptance record. | EXP03+ |
| EXP07 | POST-failure detection → auto-revert; SOL checklist automation for X9-side changes. | EXP06, much later |

EXP01 is deliberately first: it defines the contracts every later slice implements against, and it
is the piece most prone to subtle statistical dishonesty, so it gets the heaviest testing.

## What this is not

- Not a benchmark suite. Three tiny workloads answering specific questions, not a performance lab.
- Not unattended optimization. The agent may propose and explain; persons approve every mutation.
- Not a replacement for the fan controller's protections. Limits, full-speed-first and hand-back
  are untouched; experiment aborts defer to them.

## As implemented — EXP01–EXP03, 19 December 2026

The first three slices are built and offline-verified. Nothing here has run on hardware; EXP06 is
the first slice that touches a machine, coordinated per its card.

### The state machine as implemented

```
proposed ──(boot proposal approved, each run)──> collecting-baseline ──(arm complete)──>
awaiting-change ──(change confirmed in effect)──> collecting-batch ──(arm complete)──>
comparing ──(comparison computed)──> awaiting-decision ──(person decides)──> kept | reverted | inconclusive
                                                     abandoned — reachable from every non-final state
```

Within each arm the same run cycle repeats `runs_per_arm` times:

1. **Boot proposal opened** — one `open_proposal` (kind `experiment`) whose digest is the exact
   `experiment_boot` tool call. The proposal text spells out the whole composite: netboot menu
   arming (hub-wide exposure warning included), one-time network boot, power action, and the fact
   that a person still starts the runner at the console. Telemetry must be fresh before a boot is
   even proposed; if it is not, the experiment waits and says why.
2. **Approval** — a person approves or declines on the Hub page. Decline, expiry (4 h) and any
   boot failure park the experiment (`awaiting_person`): nothing re-asks or re-boots on its own;
   only the person's explicit retry un-parks it.
3. **The boot composite** — arming records the previous netboot selection; the power action is
   never guessed from a transitional state; every step's outcome is recorded, and a part-way
   failure rolls back what can be rolled back and says exactly how far it got. The menu is
   restored when the report arrives, the boot window passes, or the run is aborted — whichever
   comes first — and a failed restore raises a hub alert rather than pretending.
4. **In flight** — the run waits for its bench report with a deadline (boot window + workload
   duration + slack). A missed deadline or telemetry going stale mid-run aborts the run with the
   reason recorded; aborted runs never enter comparisons but stay in the attempts list, evidence
   attached.
5. **Assembly** — the report (matched by machine-id slug, workload and receive window; consumed
   exactly once) is assembled with the fan controller's telemetry over monotonic-anchored phase
   windows. Freshly booted targets can have wrong clocks, so windows are rebuilt in monotonic
   space anchored at the store's `recorded_at` and the clock offset is recorded as evidence.
   `experiment.validate_run` decides whether the run is a measurement; only completed valid runs
   enter the arm.
6. **Comparing** — `experiment.compare_experiment` produces per-metric verdicts with their
   numbers; the summary and any validation problems are attached to the experiment, and the
   person's keep/revert/inconclusive decision is recorded as exactly that — a record, never
   itself a mutation. A "reverted" decision explicitly says the rollback belongs to the change's
   own machinery.

### What still requires a person, every time

- approving every boot (each run its own approval) and the change confirmation;
- applying the change itself (or approving it in the BIOS / fan-tuning plan machinery);
- starting the runner on the booted machine (no automated launcher in the rescue image yet);
- the keep/revert/inconclusive decision and any rollback;
- retrying or abandoning after anything fails.

### Integration gaps, honestly

- **The netboot-write service grant now exists in code (#76).** kvm-web writes a scoped service
  token (`/run/kvm/netboot.token`, following the monitor/audit-token pattern) authorizing exactly
  `POST /api/boot/select` and the new `POST /api/boot/clear`; a bad token never falls through to
  session auth, sessions keep full access, and the audit names the credential. The orchestrator
  carries it for the menu writes. Until deployed, production still refuses as before.
- **The selection can now be cleared back to local-disk boot.** `POST /api/boot/clear` empties
  the selection with the same write/persist/rollback discipline as a selection; restore after a
  run with no prior selection is one POST instead of the recorded failure it was.
- **Experiments bind to the one server the hub's fan controller watches** (the telemetry source),
  identified by BMC-reported board/serial/GUID — the same binding as fan tuning. Multi-server
  experiments need per-server telemetry first.
- The approval, deadline, staleness, assembly and comparison machinery is exercised end to end
  against fakes in `tests/test_experiment_orchestrator.py` (20 tests); the state machine itself
  has never driven real hardware.

## As implemented — EXP05 validation of tuning suggestions, 19 December 2026

The tuning integration is built and offline-verified: a rule-based fan-tuning suggestion can be
validated by measurement instead of trusted on the rules' say-so. Nothing here has run on
hardware; the same EXP06 prerequisites gate it.

### The choreography as implemented

`POST /hub/api/thermal/validate` (or the `validate_thermal_tuning` MCP tool) stores the current
suggestion as a tuning plan in preview and creates the measurement experiment in one step: the
plan is the experiment's change-set (`thermal-plan`, by id), linked both ways, one validation at
a time. Then:

1. The experiment starts measuring at once — its boot proposals wait on the person's approvals
   exactly as any experiment's do. The tuning plan does **not** ask for application approval yet:
   the baseline must measure the pre-change policy first.
2. When the baseline arm completes and the experiment reaches its change gate, the hub's
   reconciliation opens the plan's own approval — the same approval any tuning application needs,
   nothing bypassed. The person applies the change there, then confirms at the experiment's gate.
3. The batch arm measures the changed policy; the person records keep/revert/inconclusive as
   always.
4. The validation ends with the evidence attached (the full comparison, verdicts and decision):
   **validated** on keep, **refuted** on revert, **inconclusive** on inconclusive — each an
   outcome, none a failure. A refuted validation proposes the rollback, which waits for its own
   approval like every thermal change; approving it restores the pre-experiment policy, so the
   refuted suggestion never stands. If the measurement never happens — the application is
   declined, the experiment is abandoned, the plan expires waiting — the validation ends
   **incomplete** with the reason, and the suggestion is never applied at all.

Two honesty properties are tested directly. The application approval can never surface before the
baseline is measured, however the poller interleaves. And a confirmation approved at the gate
without ever applying the plan measures nothing — the validation ends incomplete saying exactly
that, because keep/revert on a measurement that never included the change would be a lie.

On the card's "never applied" wording: measuring a change requires the change to be in effect
during the batch arm — that is what measuring means. The honest reading is **never retained**: a
measurement-refuted suggestion ends with the machine's policy where it started (through the
approval-gated rollback), never as the validated policy, and a suggestion whose measurement never
happens is never applied at all.

### Which rule-based suggestions measurement replaced, and which it did not

The sidecar's rules make three kinds of suggestion (services/kvm-bmc/tuning.py):

- **cooler** — a sensor class reached its limit, or sat over target near it, so its target steps
  down. This is a *safety correction*, not a trade-off hypothesis: the hardware is already
  running where it should not, and the direction of the fix is not in doubt. Measurement does
  **not** replace this rule. Validating it is not wrong — the batch arm quantifies what the
  correction costs in fan work — but gating a safety response behind a multi-hour measurement
  cycle would itself be the risk, and the rule's own warning ("already at the lowest target:
  check the airflow or the load") covers the case the measurement would reveal, fans saturated
  and correction impossible. Propose and apply these directly; validate only if the cost
  question genuinely matters.
- **undo** — a target lowered earlier steps back up when the class keeps its margin yet the fans
  keep working. This is a *trade-off hypothesis*: the bet is that temperatures stay acceptable
  while fan work drops. The rules cannot verify the bet — they only re-read the same history
  they already trusted. **This is what measurement replaces.** The verdicts show the actual
  temperature cost against the actual fan-duty and power benefit, per metric, against noise
  floors; inconclusive is an outcome rather than the rule's silent assumption.
- **quieter** — everything sits far below target with the fans at their floor, so the next
  quieter profile lowers the floor. The same trade-off hypothesis in profile form, and equally
  **replaced by measurement** — the more so because it is the loosest change and the existing
  machinery already treats loosening as the dangerous direction (the settling-window check
  auto-reverts a loosening plan that lets a sensor reach its limit; that check still runs as the
  safety net underneath every validation).

The implementation does not enforce this division — `validate` accepts whatever the current
suggestion is, and the plan records `loosens` either way — because the person choosing validation
is already making the deliberate choice, and even a safety correction's measurement is evidence
rather than harm. But the write-up is the guidance: measurement exists for the loosening bets;
the safety corrections never needed it.

### What this integration does not do

- It does not apply anything itself — every boot, power action and policy change rides the
  existing approvals (experiment boot proposals, the plan's own application approval, the
  experiment's decision).
- It has no UI of its own: the experiment is proposed and watched on the experiments page, the
  plan's approval surfaces on the Hub page when the gate opens, and the validation outcome is
  readable in the plan through the API. A surfaced validation panel is a UI slice nobody has
  claimed.
- Multi-server validation waits on multi-server telemetry, same as experiments themselves.
- It is exercised end to end against fakes in `tests/test_thermal_experiment.py` (10 tests: the
  full choreography, the refuted-with-rollback end state, noise-driven inconclusive, the
  never-applied honesty cases, the route) — and has never driven real hardware.
