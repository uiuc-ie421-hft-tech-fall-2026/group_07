# Memory — Slot Reporting Pipeline

```
memtest / MCE / BMC SEL
        │
        ▼
normalize → MemoryFinding JSON
        │
        ├──► inventory (Feature 2 SMBIOS)
        ├──► audit log
        ├──► dashboard CAD highlight (Feature 9)
        └──► agent triage priors (Feature 11)
```

### MemoryFinding schema (draft)

```json
{
  "machine_id": "...",
  "slot_label": "A2",
  "locator": "CPU0_DIMM_A2",
  "part_number": "...",
  "serial": "...",
  "evidence": ["memtest: addr ...", "sel: ..."],
  "actionable": ["reseat", "run_ppr", "replace"],
  "confidence": 0.8
}
```

### APIs

- `POST /api/diagnostics/memory` — ingest finding (from agent or utility script)
- `GET /api/diagnostics/memory/latest`

## Acceptance

- End-to-end: boot memtest → (manual or agent) submit finding → UI shows slot red
