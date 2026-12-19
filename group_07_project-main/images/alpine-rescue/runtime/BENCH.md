# Rescue bench: measured workload runs

`rescue-bench` executes a workload spec in phases and prints the run's in-band report as one
JSON object on stdout. It is the measurement half of the experiment loop
(`plans/EXPERIMENT-LOOP-2026-12-19.md`): the hub compares what the BMC saw during these phases
across a baseline arm and a batch arm, so what exactly ran here decides what the numbers mean.

## Running it

The spec is a literal KEY=VALUE file (never sourced), provisioned per boot at
`/etc/kvm-bench.conf`:

```
WORKLOAD=cpu-burn/1
PHASE=settle:300
PHASE=load:600
PHASE=recovery:300
LOAD_KIND=cpu
LOAD_WORKERS=all
```

Phases run in order. `settle` and `recovery` are idle waits; `load` is throughput-measured work.
Progress goes to stderr; the report goes to stdout at the end, whatever the outcome.

```
rescue-bench | tee /work/target-01/run1.json
rescue-bench-report /work/target-01/run1.json      # post it to the hub
```

A bench run takes minutes. Keep the file: if the post fails, `rescue-bench-report FILE` retries
without re-running anything. `rescue-bench-report` with no argument reads stdin, so
`rescue-bench | rescue-bench-report` works when persistence does not matter.

## What the load is (and what it means)

Busybox-only, RAM-only, no disk, no network beyond the report:

- `LOAD_KIND=cpu`: N workers each hash the same fixed 16 MiB file with sha256sum in a loop.
  One iteration is one unit. This is the heat load.
- `LOAD_KIND=memory`: N workers sweep disjoint slices of one shared region file of
  `LOAD_SIZE_MIB` MiB — write zeros, read back, one sweep is one unit. Everything is tmpfs, so
  every pass is genuine memory traffic. The runner refuses the load if the footprint exceeds
  half of MemAvailable: it must measure the machine, not push it into swap-less memory pressure.

`units_per_s` is total units over the time the workers were actually running — including the
overshoot of one in-flight iteration per worker after the phase deadline. It compares within
one machine and one workload version, never across machines, never across workload versions.
It answers "did the machine get slower or faster at the same work", nothing more.

## Aborts are honest

SIGTERM or SIGINT stops the load within seconds. Whatever has been measured is still reported —
completed phases in full, the interrupted phase marked `"interrupted":true` with its truncated
window — and the outcome is `aborted`. The exit status is non-zero for an aborted run; the
report on stdout is the evidence either way. A kill before execution begins yields no report,
because there is nothing to report.

## Clock truth

The boot network may have no time service, so a freshly booted target's clock can be wrong.
Every phase carries its monotonic uptime pair next to the epoch window: the monotonic pair
cannot jump, so a clock correction mid-run is visible in the report rather than silently
corrupting it. The hub records its own receive time with each report. Phase durations come from
monotonic time internally, so they are correct even when the epoch labels are not.

## What this is not

The runner executes the spec it is given; it does not know the workload catalog. The hub
provisions specs from the catalog and cross-checks the report's echoed load parameters against
it (`validate_run` in services/kvm-hub/experiment.py) — a report whose echo contradicts its
workload label never enters a comparison. Nothing here reboots the machine, writes its disks,
or tunes anything: it is a meter, not a knob.
