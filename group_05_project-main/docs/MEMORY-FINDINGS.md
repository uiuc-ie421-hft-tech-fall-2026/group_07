# Memory finding records

The authenticated `POST /api/diagnostics/memory` accepts a manual or tool-produced finding with `machine_id`, `slot_label`, `evidence` (string array), `actionable` (string array), and numeric `confidence` from 0 to 1. `locator`, `part_number`, and `serial` are optional. The server adds `recorded_at` and `recorded_by`, appends a private JSONL record, and writes an audit event. `GET /api/diagnostics/memory/latest` returns the most recent record or `null`; `/history` returns the last 100 valid records. The path defaults to `/var/lib/kvm/diagnostics/memory.jsonl` and can be overridden with `KVM_MEMORY_FINDINGS_PATH` for tests.

This API stores evidence; it does not verify a DIMM fault, map addresses to slots, run memtest, or authorize the actions listed in `actionable`. The UI should label the evidence source and confidence. Hardware collection and inventory mapping remain separate steps.

`GET /api/diagnostics/report` downloads a JSON maintenance snapshot with the latest reviewed inventory per machine, the last 100 valid memory findings, and recent audit events. Its `verification` field is `recorded-evidence-only`; sensor and hardware state are outside this report until those collectors exist.
