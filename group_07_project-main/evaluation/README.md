# Fault-run scoring

Record each controlled fault run in a JSON file shaped like `example.json`. Use UTC timestamps for injection and confirmed recovery. Include references to retained logs, snapshots, findings, and operator notes. `expected_first_tests` is the reviewed set of sensible initial tests for that fault; `agent_first_test` is the agent's actual first choice or `null` if the agent was not used. Label replayed observations as `replay`.

Run `python3 evaluation/score.py runs.json --output report.json` from the project root. The scorer calculates time to recovery and first-test correctness, and indicates whether at least two hardware runs and their agent first tests were recorded. It refuses malformed records and will not overwrite an existing report. Use the test IDs the agent emits (`check_power_state`, `read_bmc_events`, `collect_edac`): the summary lists any ID outside that catalog under `unrecognized_test_ids`, because a misspelt expected test would otherwise count as a wrong first test. The summary also reports the median time to recovery across hardware runs. The sample is replay data and is not evaluation evidence.

This tool does not inject faults, verify recovery, or judge whether the expected tests were appropriate. An operator must record and review those facts on the actual target.
