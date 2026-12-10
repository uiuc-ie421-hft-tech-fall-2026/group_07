# Read-only triage prototype

`python3 agent/triage.py agent/example-observation.json` (or `-` to read an observation from standard input) returns a hypothesis, its evidence and uncertainty, and one low-risk first test. The input is an explicitly supplied observation bundle. The example is a fixture, not a live target reading. The rules never execute a tool, actuate power, clear CMOS, or claim a diagnosis from a stale video frame or an unverified memory finding.

When the observation carries live BMC health and `bmc_sensors`, flagged sensors are used as evidence: a critical fan suggests `fan_failure`, a flagged temperature `overtemp`, and a critical supply or voltage rail `power_supply`, each with a read-only first test. Sensors are ignored when the BMC is stale or unreachable, and a target reported off is treated as a power-path question first, since stopped fans are expected then.

The console's **Run read-only first test** button now collects the live observation through the signed-in local API, runs one selected GET or BMC read, and stores the result in the hub's agent state directory. The operator can take over the session. A manual rescue EDAC test is recorded as needing an operator; the hub never runs it. This is one supervised first test, not a multi-step remediation workflow. Image interpretation and verified outcomes remain open. Keep `AUTO_REMEDIATE_AFTER_TRIAGE=0` and `AUTO_DESTRUCTIVE=0`.

For an automatic read-only first test, the hub repeats the same read and records
`verification.status` as `confirmed`, `changed`, or `inconclusive`. A manual test
records `not_run`. A repeated reading only checks consistency at that moment;
it does not establish recovery or a fault diagnosis. The console shows this
follow-up state and the session retains both readings across a restart.

`GET /hub/api/agent/playbook/preview` uses the same live observation and
single-target BMC check as a run. `POST /hub/api/agent/playbook` may include
`expected_test`; if the recommendation changed, the hub refuses to run a
different test and the operator should review a new preview.

After a successful BMC sensor or event read, the session offers one different
read-only BMC follow-up (`read_bmc_events` after sensors, or sensors after
events). An operator must trigger `POST /hub/api/agent/playbook/continue` with
the session ID and expected test. The hub records both steps and their repeat
reads in the private session file; a takeover or a stale test ID blocks the
follow-up. This gathers corroborating evidence only and never changes power,
boot media, fan settings, or the target OS.

`triage-cases.json` lists observations with the expected cause and first test. `tests/test_triage.py` and the console copy of the rules in `web/triage_rules.js` are both checked against it, so change the rules in both places and extend the cases together.
