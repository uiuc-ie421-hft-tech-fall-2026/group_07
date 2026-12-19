# Fault-run scoring

Record each controlled fault run in a JSON file shaped like `example.json`. Use UTC timestamps for injection and confirmed recovery. Include references to retained logs, snapshots, findings, and operator notes. `expected_first_tests` is the reviewed set of sensible initial tests for that fault; `agent_first_test` is the agent's actual first choice or `null` if the agent was not used. Label replayed observations as `replay`.

Run `python3 evaluation/score.py runs.json --output report.json` from the project root. The scorer calculates time to recovery and first-test correctness, and indicates whether at least two hardware runs and their agent first tests were recorded. It refuses malformed records and will not overwrite an existing report. Use the test IDs the agent emits (`check_power_state`, `read_bmc_events`, `collect_edac`): the summary lists any ID outside that catalog under `unrecognized_test_ids`, because a misspelt expected test would otherwise count as a wrong first test. The summary also reports the median time to recovery across hardware runs. The sample is replay data and is not evaluation evidence.

Records may also carry the times of each stage (`detected_at`, `approved_at`, `action_at`) and an `outcome`. The scorer then reports detection, approval, action and verification intervals for that run. A top-level `incomplete` array lists runs that cannot be scored, each as `{"scenario_id", "reasons"}`; the summary counts and lists them (`incomplete_run_count`, `incomplete_runs`) rather than dropping them. The hub's hung-host recovery playbook writes this format (`GET /hub/api/agent/recovery/runs`; see `docs/HUNG-HOST-RECOVERY.md`).

## Running T12 with `fault_run.py`

`evaluation/fault_run.py` turns the T12 runs into a few commands. It needs the console's session cookie in `KVM_SESSION_COOKIE` (or `--cookie-file`), never on the command line, and it never approves anything.

- Fault 1, hung OS, through the hub's recovery playbook: `python3 evaluation/fault_run.py hung-os --hub https://<hub> --server x9-lab --expect check_power_state,read_bmc_events --inject "ssh <target> 'echo c | sudo tee /proc/sysrq-trigger'" --out runs/hung-os-1`. Without `--yes` it only checks that the hub watches the target and its OS check passes, and prints what it would do. With `--yes` it records the expected first tests, runs the injection command, records the injection time, and prints each state until the run ends. When the hub proposes the reset, it prints the Hub page link where a person approves or declines it. It then saves the hub's run records (`runs.json`), the session and its own notes in the new `--out` folder.
- Fault 2, won't boot, or any fault timed by hand: `python3 evaluation/fault_run.py record --runs runs/manual.json --scenario wont-boot-1 --injected <UTC> --recovered <UTC or now> --expect check_power_state --first-test <the agent's first test> --criterion "<fixed before the run>" --evidence <file> ...`. It applies the scorer's checks before writing anything.
- Score them together: `python3 evaluation/fault_run.py score runs/hung-os-1/runs.json runs/manual.json --output runs/report.json`. It says whether the two hardware runs M8 needs are there.

`make test-evaluation` runs fault 1 end to end against the real hub API and the fake X9, with a stand-in for the person who approves.

`score.py` does not inject faults, verify recovery, or judge whether the expected tests were appropriate. An operator must record and review those facts on the actual target.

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
