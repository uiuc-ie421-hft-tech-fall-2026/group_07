# Read-only triage prototype

`python3 agent/triage.py agent/example-observation.json` returns a hypothesis, its evidence and uncertainty, and one low-risk first test. The input is an explicitly supplied observation bundle. The example is a fixture, not a live target reading. The rules never execute a tool, actuate power, clear CMOS, or claim a diagnosis from a stale video frame or an unverified memory finding.

This is a foundation for the supervised agent workflow. Live observation collection, test execution through authenticated APIs, session state, human takeover, approval tokens for sensitive actions, and outcome verification remain to be integrated. Keep `AUTO_REMEDIATE_AFTER_TRIAGE=0` and `AUTO_DESTRUCTIVE=0` until those gates exist.
