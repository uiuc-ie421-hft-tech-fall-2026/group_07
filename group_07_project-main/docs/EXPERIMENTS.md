# Measurement experiments: the operator flow

An experiment answers one question about the server the hub's fan controller watches: *does this
change improve the numbers under a defined workload?* This is the operator-facing flow of the
experiment loop — the design and its honesty rules live in
`plans/EXPERIMENT-LOOP-2026-12-19.md`, the bench runner in `images/alpine-rescue/runtime/BENCH.md`.
Nothing here has run on hardware yet; the flow below is what the product implements, verified
offline against fakes.

## The shape of it

The Experiments page (`/experiments.html`, linked from the Servers and Hub topbars) is where you
propose an experiment, watch its runs, read the comparison and take the decision. The machine-touching
steps — every run's boot, and the confirmation that the change is in effect — are **not** decided
here: they are proposals on the Hub page, the same approval machinery as BIOS plans and fan tuning.
The experiments page points there; it never reimplements approvals.

## Proposing

You pick the workload (cpu-burn, mem-burn or idle), the bench image (a netboot image id), how many
runs per arm (1–4; more runs separate signal from noise better), and what the change is — manual
(a person applies it), a BIOS or fan-tuning plan, or none (a no-op experiment measuring run-to-run
variance — the right first experiment on any machine). The server field is prefilled with the one
server experiments can bind to: the one the hub's fan controller watches, because its telemetry is
the measurement channel.

## What happens, step by step

1. **Baseline runs.** For each run the hub opens a boot proposal on the Hub page. Approving it arms
   the netboot menu with the bench image (the menu is hub-wide — the proposal text says exactly what
   that means), points the server's next boot at the network and power-cycles it. On the booted
   machine **you still start the runner at the console** — the rescue image has no automated launcher
   yet; the workload spec the run needs is in the experiment record and the proposal text. When the
   run's report arrives, the hub assembles it with the BMC-side telemetry over the same time windows
   and validates it before it counts.
2. **The change.** When the baseline arm is complete, a confirmation proposal waits on the Hub page.
   You apply the change (or approve it in the plan machinery, which asks its own approval) and then
   approve the confirmation: the experiment never mutates anything itself.
3. **Batch runs.** Same boot cycle, now measuring with the change in effect.
4. **The comparison.** Per-metric verdicts with their numbers: each arm's median, spread and run
   count, the delta, the noise floor applied, and the verdict — improvement, regression, inconclusive
   or no-data. Inconclusive is an outcome of a measurement, not a failure. If the experiment record
   has validation problems the page says so before the verdicts, because they must not be acted on.
5. **The decision.** Keep, revert or inconclusive — recorded as exactly that: a record. Reverting
   does not itself roll anything back; the rollback belongs to the change's own machinery, which
   asks its own approvals.

## When things go wrong

A run whose report never arrives before its deadline, or whose telemetry goes stale mid-run, is
aborted with the reason recorded — aborted runs never enter comparisons but stay visible in the
attempt history, evidence attached. After any failure the experiment **parks**: nothing re-asks or
re-boots on its own. You read what happened, then retry the step or abandon the experiment. There is
no automatic retry anywhere in the loop, because after something went wrong the honest question is
whether trying again even makes sense.

Abandoning while a boot step is running stops it before its next write and undoes what it had
written. A power action already being sent cannot be recalled; the hub raises an alert if that
happens. The one thing the hub does retry by itself is putting the netboot selection back, also for
abandoned experiments and after a restart. It changes nothing if the menu no longer holds that
experiment's bench image.

## The first experiment on a machine: no-op variance

Before any real change batch, run the control experiment: choose **None — measure the variance**.
The exact workload, bench image, machine and runner procedure must stay unchanged across the runs.
Use at least two runs per arm so the flattened no-op population can reach the analyzer's four-run
minimum; more runs are better evidence. Every boot still needs its own approval, and aborted or
invalid attempts stay visible in the attempt history rather than counting as measurements.

A no-op experiment has no changed arm. Its ordinary comparison can therefore never be evidence
that anything improved or regressed; it only compares two labels applied to the same condition.
When the experiment asks for a decision, **inconclusive** is the honest record because there is no
change to keep or revert. The variance-study evidence is separate: the offline analyzer
`services/kvm-hub/experiment_variance.py` validates that the record really is a completed no-op
experiment, flattens the identical baseline/batch arms, keeps attempts explicitly excluded, checks
machine/workload identity, timing and telemetry integrity, and emits deterministic JSON describing
run-to-run spread, conservative noise-floor margins, throughput repeatability and qualitative
thermal-settling evidence. The JSON records which strong machine-identity keys were present but
redacts the exact serial/GUID values. Missing fan or temperature telemetry makes the study
`uncertain`; missing power telemetry remains ordinary `no-data`, not a failure. `measured` is
the only outcome usable as comparison noise-floor evidence; `uncertain`, `insufficient_data` and
`rejected` say exactly why not.

The analyzer remains offline: no UI panel or orchestration action consumes its output yet, and it
never boots, powers or changes a machine. For the dated evidence record, export the experiment JSON
(for example the `GET /hub/api/experiments/<id>` response body) onto a machine where the release
tree is available, then run:

```bash
python3 scripts/analyze_experiment_variance.py experiment.json -o variance-analysis.json
```

The command also accepts a bare experiment object or the hub's `experiments.json` state file (with
`--experiment <id>` when the file holds more than one experiment). Its output is the analyzer's
canonical deterministic JSON; `measured`, `uncertain`, `insufficient_data` and `rejected` are
analysis outcomes, not process failures. Input/usage errors exit nonzero. The full study design and
result contract are in `plans/EXPERIMENT-LOOP-2026-12-19.md`.

## What is not built yet

- Experiments bind to the single fan-controlled server. Multi-server experiments need per-server
  telemetry first.
- The validation outcome of a measured tuning suggestion is readable in the plan through the API;
  a surfaced validation panel is a UI slice nobody has claimed.

## Validating a fan tuning suggestion by measurement

When the fan tuning rules suggest a change — most importantly the loosening bets, a target raised
back or a quieter profile — you can have the measurement loop test the suggestion instead of
trusting the rules: `POST /hub/api/thermal/validate` with the workload, the bench image and the
runs per arm (or the `validate_thermal_tuning` tool), with fan tuning mode on and a current
suggestion in place.

The suggestion becomes the experiment's change-set and the experiment is proposed at once. The
baseline measures the pre-change policy first; the tuning plan's own application approval surfaces
on the Hub page only when the experiment reaches its change gate — never before. You apply the
change through that approval, confirm at the gate, and the batch arm measures it. When you record
the experiment's decision, the validation ends with the evidence attached to the plan: validated
on keep, refuted on revert (the rollback is proposed, and restoring the pre-experiment policy is
its own approval — the refuted suggestion never stands), inconclusive on inconclusive. If the
measurement never happens, the validation ends incomplete with the reason and the suggestion is
never applied at all. Which suggestions measurement replaces and which it does not is written up
in the design document (plans/EXPERIMENT-LOOP-2026-12-19.md).
