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
