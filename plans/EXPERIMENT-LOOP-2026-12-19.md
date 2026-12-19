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
