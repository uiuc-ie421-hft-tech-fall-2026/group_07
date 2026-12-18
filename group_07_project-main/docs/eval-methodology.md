# Interpreting recovery evaluation

For each injected fault, record the fault and target identity, injection time,
first observation, agent's suggested first test, operator-selected first test,
action and approval, recovery criterion, and time that criterion was observed.
Keep raw API or console evidence with the run record.

**Time to recovery (TTR)** is the elapsed time from recorded injection to the
first observed satisfaction of the predeclared recovery criterion. Report
missing timestamps or an unrecovered target as incomplete; do not substitute
service readiness for recovered target behavior. Separate detection,
diagnosis, action, and verification intervals when timestamps allow.

**First-test correctness** compares the first suggested test with the set of
acceptable first tests written before the run. A later correct suggestion does
not repair an incorrect first suggestion. Record whether the operator actually
ran the suggestion. Evaluate two faults independently before aggregating.

The existing scorer and record schema live in `evaluation/`. Its synthetic
tests verify arithmetic and validation, not real recovery. M8 acceptance still
requires two reviewed, authorized target fault injections. Do not reboot or
reset the current Debian target just to fill the evaluation table.

Score hardware and replay accuracy separately. A missing suggestion contributes
to neither the numerator nor the denominator. Check first-test coverage as well
as accuracy. All recorded stage times must be chronological even when a stage
is omitted. Only adjacent recorded stages yield individual intervals.
See [the offline boot rehearsal](../evaluation/README.md#rehearsing-the-second-fault-offline)
for a synthetic example that exercises triage without touching a target.
