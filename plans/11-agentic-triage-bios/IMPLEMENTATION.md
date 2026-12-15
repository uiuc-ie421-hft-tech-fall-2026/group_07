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

## Built (2026-12-15): BIOS optimize mode (S7)

A first, useful cut of the optimization mode, without the benchmark loop. Code:
`services/kvm-mcp/bios.py`, `services/kvm-hub/bios_optimize.py`, `web/bios.html`; doc:
`group_07_project-main/docs/BIOS-OPTIMIZE.md`; tests: `make test-bios-optimize`,
`tests/bios_ui.test.cjs`.

| Planned | Built |
|---|---|
| `POST /api/agent/mode {mode:"optimize"}`, admin | `PUT /hub/api/bios/mode {enabled}`, admin, off by default, audited |
| Snapshot: Redfish `Bios.Attributes` | Read live with the attribute registry and pending values; each plan keeps the changed attributes' earlier values, used by rollback |
| Snapshot without Redfish: screenshot + OCR menu hash | A structured *record* of the values seen in setup, by a person (reviewed) or the agent (`record_bios_settings`, unreviewed); OCR is not used |
| Change batch with approval | A plan per profile (virtualization, low power, netboot-ready) proposed through `AgentHost.open_proposal`; `apply_bios_plan` needs access=full, so an admin approves |
| Apply, reboot | Redfish: PATCH to `@Redfish.Settings` with ApplyTime OnReset; the reset is a separate approved power action. X9: a keystroke checklist for a person; nothing is sent by the hub |
| Compare, keep or revert | Verify (Redfish read-back, or a new record after a full power cycle); rollback is a new plan, approved the same way |
| Fan policy interaction | Warnings: low power with fans at full, Turbo with a quiet BMC fan mode |
| Benchmarks, auto-revert on POST failure, service keys | Not built |

On the X9 the CMOS battery warning matters: a change saved on 2026-12-15 did not survive a reboot, so
every X9 checklist ends with a check after a full power cycle.
