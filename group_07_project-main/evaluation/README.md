# Fault-run scoring

Record each controlled fault run in a JSON file shaped like `example.json`. Use UTC timestamps for injection and confirmed recovery. Include references to retained logs, snapshots, findings, and operator notes. `expected_first_tests` is the reviewed set of sensible initial tests for that fault; `agent_first_test` is the agent's actual first choice or `null` if the agent was not used. Label replayed observations as `replay`.

Run `python3 evaluation/score.py runs.json --output report.json` from the project root. The scorer calculates time to recovery and first-test correctness, and indicates whether at least two hardware runs and their agent first tests were recorded. It refuses malformed records and will not overwrite an existing report. Use the test IDs the agent emits (`check_power_state`, `read_bmc_events`, `collect_edac`): the summary lists any ID outside that catalog under `unrecognized_test_ids`, because a misspelt expected test would otherwise count as a wrong first test. The summary also reports the median time to recovery across hardware runs. The sample is replay data and is not evaluation evidence.

Records may also carry the times of each stage (`detected_at`, `approved_at`, `action_at`) and an `outcome`. The scorer then reports detection, approval, action and verification intervals for that run. A top-level `incomplete` array lists runs that cannot be scored, each as `{"scenario_id", "reasons"}`; the summary counts and lists them (`incomplete_run_count`, `incomplete_runs`) rather than dropping them. The hub's hung-host recovery playbook writes this format (`GET /hub/api/agent/recovery/runs`; see `docs/HUNG-HOST-RECOVERY.md`).

## Reading the review table

The original `summary` counts runs. The separate `review.hardware` and `review.replay`
tables count distinct named fault classes, observed choices and comparable choices.
A missing or invalid fault label adds no class. Coverage divides the respective counts by
completed runs in that mode. Accuracy divides accepted choices by comparable choices.
A choice is comparable only if it and all expected tests are in the available catalog.
Undefined rates are JSON `null`. Incomplete attempts appear separately.

For example, two hardware trials of the same fault with one correct choice and one
missing choice yield these fields in `review.hardware`:

```json
{"run_count":2,"distinct_fault_count":1,"observed_count":1,"comparable_count":1,
 "accepted_count":1,"first_test_coverage":0.5,"accuracy_among_comparable":1.0}
```

Every hardware case is queued for human review. Check the cited evidence, the approved
scope, the time source, actual recovery and first choice, and confirm two distinct
faults before reporting acceptance. JSON alone does not establish live verification.

## Wider operator/agent comparison report

Completed run records may carry optional lowercase identifiers for the wider original
evaluation: `cohort` (`operator`, `agent_assisted` or `agent_unassisted`),
`scenario_key`, `environment`, `outcome_criterion`, `boot_mode` and `link`.
`operator_first_test` records the human first choice, `verified_resolution` is a
boolean separate from the existence of a recovery timestamp, and `intervention` is
an optional boolean recording whether an operator had to intervene. Incomplete
entries may carry the same validated optional metadata (`mode`, `cohort`, `outcome`,
`intervention`, `evidence`, and context identifiers) either at top level or inside a
nested `record` object (as written by `fault_run.py`). These fields are claims
to check against retained evidence; the scorer does not authenticate the reviewer.

`wider_evaluation` keeps this wider report outside the binding M8 review. Explicit
`operator` cohort baselines also stay outside the M8 agent-trial counts and hardware
review rows, while remaining visible in the wider cohort and matched-comparison
report. Cohort tables are split into `hardware` and `replay` so synthetic rows never
pool with real runs. Each cohort reports `completed_count` (also `run_count`),
`incomplete_count`, `attempt_count` (`completed_count + incomplete_count`),
`completion_rate`, `intervention_count`, `outcome_counts`, `incomplete_runs`, and
`verified_resolution.rate_over_attempts`, so incomplete and intervention attempts
remain visible in assisted and unassisted denominators rather than being dropped.
Incomplete entries that omit `mode` are reported under `unclassified_incomplete`
instead of being pooled into `hardware` or `replay`. Cohort tables count operator
and agent first-choice correctness only when the recorded choice and every expected
test are recognized by the current agent catalog; verified/not-verified and missing
resolution marks, total and per-phase time-to-recovery medians in seconds (over
completed runs only), missing phase counts, and raw evidence references remain
independent of that catalog check. Boot-mode and link figures include only
completed hardware rows that carry those labels.

A timing comparison is attempted only when exactly one operator row and exactly one
agent row share the same `scenario_key`, `environment` and `outcome_criterion` in
completed hardware records. Replay rows are excluded, incomplete attempts never
acquire a zero recovery time (incomplete hardware rows appear in `excluded_records`
with reason `incomplete_run`), and missing baselines, missing agent rows, missing
metadata or duplicate matches stay visible in `excluded_records`. Each matched pair
reports total and common-phase `agent_minus_operator` seconds. When no pair exists
the status is `unavailable_no_matched_pairs`; the report deliberately has no speedup
or improvement field, so zero pairs can never become a zero-speedup claim.

## Running T12 with `fault_run.py`

Freeze one reviewed plan per new run folder before any intervention. Use the [schema](plan.schema.json)
and the synthetic [hung OS](plan-hung-os.json) and [boot](plan-boot.json) examples. Replace sample
values with the reviewed target alias, scope reference, observer alias, UTC review time, expected
first tests, recovery criterion and abort condition. Keep secrets, commands and console text out of plans.
An operator must verify authorization and the actual target of any supplied command.

1. Run `python3 evaluation/fault_run.py plan --plan review.json --out runs/case-1` offline.
   It writes a read-only `reviewed-plan.json`. The identifier is SHA-256 of sorted compact JSON
   after trimming text and normalizing fault and test IDs to lowercase with underscores.
   Test IDs form a sorted set checked against the triage catalog. Compare the ID with your review
   notes. The digest detects changes and does not authenticate the reviewer.
2. For hung OS, preview with `python3 evaluation/fault_run.py hung-os --hub "$HUB" --server "$ALIAS" --plan review.json --out runs/case-1`.
   Supply the session via `KVM_SESSION_COOKIE` or `--cookie-file`. Preview only reads status.
   With separate approval, `--yes` records the plan and waits for manual injection or runs the
   supplied `--inject` command. A person approves or declines a proposed reset in the Hub UI.
   A started folder cannot be reused for a second injection.
3. For a hand-timed case, use a separate frozen folder. Run
   `python3 evaluation/fault_run.py record --plan boot-review.json --server "$ALIAS" --runs runs/case-2/runs.json --scenario "$CASE" --injected "$START" --recovered "$END" --first-test read_bmc_events --evidence notes/case-2.md`.
   The default fault is `wont_boot`. Supply UTC times with seconds. Omit the first choice if unobserved.
4. Score with `python3 evaluation/fault_run.py score runs/case-1/runs.json runs/case-2/runs.json --output runs/report.json`.

For an unfinished manual attempt, replace `--recovered` and its time with
`--outcome declined`, `--outcome aborted` or `--outcome unobserved`. Include `--stopped`
when the stop time is known. Omit `--injected` if no injection was observed. For example,
a declined attempt can end with `--outcome declined --stopped "$END" --evidence notes/decision.md`.
A completed run has both UTC times in `runs`. A stopped attempt has an empty `runs` array
and one `incomplete` item with a reason and a nested record of available observations.
Use redacted relative references such as `notes/trial-1.md`. Never include command lines,
tokens or console contents. The recorder creates each file once.

Both paths require the original review file to match the frozen copy. The reviewed plan replaces
the old `--expect` and `--criterion` arguments. Use a fresh folder for each new review.
Existing run files can still be scored.

Use a hub that exports session IDs and scenario IDs. The runner snapshots known IDs before
intervention and saves only the new episode matching the target, fault, recorded injection,
detection window and reviewed first tests. A timeout, missing join or ambiguous match produces
one incomplete result and exit code 3. The hub retains its full history. Keep the observer and
hub clocks synchronized and review the saved episode against the recovery criterion.

`make test-evaluation` runs fault 1 end to end against the real hub API and the fake X9, with a stand-in for the person who approves.

`score.py` does not inject faults, verify recovery, or judge whether the expected tests were appropriate. An operator must record and review those facts on the actual target.


## Comparing boot cost offline

`evaluation/boot_cost.py` reduces hand-recorded or instrumented boot observations without contacting a server. Input is one JSON row per event with `run`, `phase`, monotonic `offset`, and `boot_type` (`ram`, `data-disk`, or `san-root`). Transfer rows carry an `artifact` (`loader`, `image`, `data`, or `other`) and may carry integer `bytes`; a missing count is reported as unknown rather than rejecting the whole trace. RAM rows carry observed memory bytes and operator waits carry a separate non-negative `duration`. Rows are grouped by run before any duration is calculated, retries add bytes, and a transfer ending without a prompt remains incomplete. A RAM loader by itself never counts as the full image transfer, absent byte evidence remains `null`, and pre-boot or otherwise negative durations are rejected.

Use `power`, `firmware`, `menu_decision`, `transfer`, `transfer_complete`, `prompt`, `operator_wait`, and `ram_usage` phases. `transfer_complete` is optional; when present it ends the measured transfer window after the last byte-count row. The report separates total boot time, time excluding operator waiting, transfer windows, artifact byte totals, maximum observed RAM, and two rates: bytes per second across the transfer window and across the adjusted boot. The synthetic cache comparison below is fixture arithmetic only, not a measured boot:

| Synthetic run | Boot type | Total s | Excluding operator s | Bytes | Transfer window s | Transfer B/s |
|---|---:|---:|---:|---:|---:|---:|
| Cache hit | ram | 12 | 10 | 612 | 1 | 612.0 |
| Cache miss | ram | 12 | 10 | 1412 | 4 | 353.0 |

Run `python3 evaluation/boot_cost.py events.json --output report.json`. The CLI creates the output once and never overwrites it. These measurements do not prove boot success, persistence, or live hardware behavior; RUN04 remains the operator evidence gate.

## Rehearsing the second fault offline

Run `python3 evaluation/replay_boot.py --output runs/boot-replay.json` to save a
synthetic trace and print its score. Omit `--output` for a read-only rehearsal.
The script feeds simulated power, video and BMC observations to the same
`agent/triage.py` rules used for recorded observations. With healthy video and a responsive BMC, the simulated
firmware message "No bootable device" leads to a read-only event log check.
Without that evidence, the default power check earns no credit. The SSH banner
flag must be a JSON boolean. A later simulated SSH banner ends the run. Seeing a kernel
screen alone is insufficient. The timestamps are fixture data. No server,
credentials, model or boot commands are involved.

`agent_first_test_correct_rate` now covers hardware only. Use
`replay_agent_first_test_correct_rate` and `replay_run_count` for rehearsals.
Compare `hardware_first_test_count` and `replay_first_test_count` with the
corresponding run counts. The CLI displays both fractions. Each rate excludes
missing first tests and is null if no test was recorded
for that mode. Earlier reports pooled both modes, so rescore mixed input
files before comparing results. Keep replay files separate from manual
hardware records even though the scorer can combine them.
