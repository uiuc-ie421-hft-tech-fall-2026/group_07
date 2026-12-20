# Memory finding records

The authenticated `POST /api/diagnostics/memory` accepts a manual or tool-produced finding with `machine_id`, `slot_label`, `evidence` (string array), `actionable` (string array), and numeric `confidence` from 0 to 1. `locator`, `part_number`, and `serial` are optional. The server adds `recorded_at` and `recorded_by`, appends a private JSONL record, and writes an audit event. `GET /api/diagnostics/memory/latest` returns the most recent record or `null`; `/history` returns the last 100 valid records. The path defaults to `/var/lib/kvm/diagnostics/memory.jsonl` and can be overridden with `KVM_MEMORY_FINDINGS_PATH` for tests.

In the console, the Diagnose tab can draft a finding from a pasted `rescue-edac` snapshot. It selects the DIMM with the most uncorrected, then corrected, errors and fills the form with the target, the DIMM label, an evidence line and a starting confidence: 0.8 with an uncorrected error, 0.5 with corrected errors only, and 0.2 lower when the kernel reports no DIMM label. Counters are since boot and may reflect a transient event, so the draft never reaches 1. Nothing is recorded until the operator reviews and submits the form. Errors counted only at controller level are reported but not drafted.

`POST /api/diagnostics/memory/resolve` with `machine_id`, `slot_label` and a `note` (what was done) closes the open finding for that slot. It appends a resolution record with the time and user, is audited, and returns 404 when there is no open finding for the slot. History and the report then show the finding with a `resolved` object; a later finding for the same slot is open again. `/api/agent/observation` reports only the latest unresolved finding, so a resolved one stops driving triage and the console's attention list. The Diagnose tab has a note field and Resolve button on each open finding.

This API stores evidence; it does not verify a DIMM fault, map addresses to slots, run memtest, or authorize the actions listed in `actionable`. The UI should label the evidence source and confidence. Hardware collection and inventory mapping remain separate steps.

`GET /api/diagnostics/report` downloads a JSON maintenance snapshot with the latest reviewed inventory per machine, the last 100 valid memory findings, and recent audit events. Its `verification` field is `recorded-evidence-only`; sensor and hardware state are outside this report until those collectors exist.

## Supervised memtest playbook

1. Confirm the target ID and plan downtime. Have an operator boot the approved memtest86+
   catalog image and retain a serial transcript or screen reading for one run.
2. Ask the agent to call `analyze_memtest` with `machine_id` and `transcript`. It accepts
   summary lines such as `Errors: 4` or `Failing Address: 0xABCDEF`. It reports the maximum
   count and up to eight addresses. It never starts a reboot or records a finding.
3. Check EDAC, MCA or the BMC event log for matching evidence. Only include a separate
   `DIMM: CPU0_A1` line when the exact locator is supported. Conflicting results and
   multiple or missing locators require review. No recognized errors does not prove a pass.
4. Paste that evidence in Diagnose → Review a memtest result. The signed-in
   `POST /hub/api/memtest` looks up the reviewed map for that machine. A unique exact
   source locator and slot label allow a draft with provisional confidence 0.5.
5. Check the physical labels and evidence before using Record finding. The map reloads
   for the draft target to show the recorded slot. Resolve the finding after verification.

## What is measured, what is derived, and what cannot be concluded (INV05)

Imported clock and EDAC observations are snapshots, each tied to the machine,
source and capture time it was recorded under:

- **Measured**: the counters and device lists inside one snapshot — nothing
  more. EDAC counts are since boot. PTP discovery is the presence of devices,
  never synchronization, offset or drift; an observation without devices is
  *unavailable*, which is not a measured zero of anything.
- **Derived**: count changes between two consecutive observations of the *same
  machine from the same source*, computed only when both counters are readable.
  A lower count is a reset boundary (reboot or counter restart), never a
  negative number of errors, and the post-reset count becomes the new baseline.
  An unavailable gap breaks comparability too: the machine may have rebooted
  inside it, so nothing is derived across it. No delta ever crosses machines —
  another target reporting the same locator starts its own sequence. Derived
  lines are labelled as derived wherever they are shown.
- **Not concluded**: reordering tolerance is not evidence. Snapshots arriving
  out of order are kept (imports deduplicate on the exact machine plus capture
  time, not on "newer than stored") and the API serves them in capture-time
  order, but a missing sample is indistinguishable from one never taken, and a
  timestamp more than a day in the future is refused at import as a clock the
  target cannot be trusted on. Gaps in history are absence of evidence, and
  only that.
