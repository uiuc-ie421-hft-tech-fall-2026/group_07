# Agent observation

Authenticated `GET /api/agent/observation` returns an observation timestamp, the current GPIO power LED state and source, and video heartbeat health. It reads existing signals and performs no control action. Missing video produces `ok: false` with a null age. BMC and memory fields are deliberately absent until a live, provenance-aware data path exists.

The JSON shape can be passed directly to `agent/triage.py` for an offline first-test recommendation. A recommendation is not a diagnosis and does not run the test. The endpoint does not create an agent session or call a model.
