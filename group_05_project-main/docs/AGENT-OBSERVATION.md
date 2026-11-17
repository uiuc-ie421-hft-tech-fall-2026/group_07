# Agent observation

Authenticated `GET /api/agent/observation` returns an observation timestamp, the current GPIO power LED state and source, and video heartbeat health. It reads existing signals and performs no control action. Missing video produces `ok: false` with a null age. `memory_finding` is the latest stored finding with its `recorded_at` and `recorded_by`, or `null`; it is recorded evidence, not a live measurement. BMC health is not included here: the console adds `bmc_health` from the authenticated `/api/bmc/health` proxy when the BMC is verified.

The JSON shape can be passed directly to `agent/triage.py` for an offline first-test recommendation (`triage.py -` reads it from standard input). The console applies the same rules in `web/triage_rules.js` and shows the result on the Overview tab. A recommendation is not a diagnosis and does not run the test. The endpoint does not create an agent session or call a model.
