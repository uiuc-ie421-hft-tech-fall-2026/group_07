# Agentic Triage & BIOS Optimization — Implementation Guide

## Goal

1. Make **triage-first** the default agent entry (hypotheses + quickest test).
2. Add optional **BIOS optimize** mode with snapshot/rollback, Redfish attrs / HID exploration, vaulted service keys.

Builds on Feature 5 runtime.

## Triage engine

### Inputs

- Latest VLM/OCR label + confidence
- Power state
- Last N SEL entries
- Sensor outliers (z-score vs peers)
- Fresh MemoryFinding
- Current boot/media attachment
- Uplink quality (deprioritize huge downloads on wwan)

### Prior table (configurable YAML)

`/etc/kvm/triage/priors.yaml` maps `label + signals → hypotheses[]` with base weights.

### Discriminating tests registry

```yaml
- id: chassis_power_check
  eta_s: 2
  tool: sensors_power
  rules_out: [psu_dead]
- id: sel_memory_check
  eta_s: 5
  tool: bmc_events
  filter: memory
- id: short_memtest
  eta_s: 600
  tool: boot_select
  args: { id: memtest86plus }
```

Engine picks **lowest eta_s** among tests that maximize info gain on top-2 hypotheses.

### Output

Publish to `/api/agent/session` for TriageCard UI. Persist session JSONL.

### Policy

- Until triage confidence ≥ τ **or** human skips: block destructive tools
- CMOS clear never appears as `next_test`
- Default `AUTO_REMEDIATE_AFTER_TRIAGE=0` — align with Feature 5; do not auto-act before triage completes

## BIOS optimization mode

### Enable

`POST /api/agent/mode` `{ "mode": "optimize" }` requires admin role.

### Snapshot

- Redfish `Bios.Attributes` → file
- Or screenshot+OCR menu hash if no Redfish

### Change batch

```json
{ "changes": [{"attr": "PowerProfile", "value": "Performance"}], "bench": "stream_1min" }
```

Requires approval; apply; reboot; run bench in utility image; compare; keep/revert.

### Service keys

`/etc/kvm/oem-keys.conf`:
```
dell_service_f2: "Ctrl+Alt+F"
```
Agent only uses listed sequences — no brute force.

### Safety

- Auto-revert on POST fail / boot loop detector (label boot_loop N times)
- Fan policy interaction: refuse “quiet” + “max turbo” without warning

## Implementation order

1. priors.yaml + session schema
2. Wire 3 quick tests
3. GUI TriageCard
4. Gate destructive playbooks on triage gate
5. Redfish BIOS snapshot on lab server
6. One optimize experiment documented
7. Service key vault (if needed for lab OEM)

## Acceptance tests

- Fault=unplugged power LED path: first test is chassis/power not memtest
- Fault=SEL memory: next test SEL/memory not CMOS
- Optimize mode disabled by default; enable leaves audit trail
