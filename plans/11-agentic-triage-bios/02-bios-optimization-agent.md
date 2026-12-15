# Agent — BIOS / Firmware Optimization Mode

> **Status (2026-12-15):** a first cut is built: profiles, comparison, reviewed plans, admin approval, Redfish apply to pending settings, X9 checklists, verify and rollback. See [IMPLEMENTATION.md](IMPLEMENTATION.md#built-2026-12-15-bios-optimize-mode-s7) and `group_07_project-main/docs/BIOS-OPTIMIZE.md`. Not built: the benchmark loop (step 4), the VLM menu graph (step 2), vaulted service keys (step 3) and auto-revert.

## Idea

After the machine is healthy, optionally optimize BIOS settings (perf vs thermals vs power) **even with bad documentation** — explore menus via HID, use Redfish BIOS attribute registries when present, apply OEM keys if required, measure impact.

## Why hard

- Menus differ by vendor; text OCR brittle
- Some settings need “secret” key sequences to unlock service menus
- Wrong tune → instability; must snapshot/rollback
- Fans-at-max policy interacts with “quiet” goals (Feature 10)

## Approach

1. **Ingest** Redfish `Bios` + `AttributeRegistry` + our BMC dump (Feature 10.02)
2. If no Redfish BIOS: VLM+OCR map of setup screens; build a menu graph over time
3. **Secret / service keys:** store as vaulted sequences per OEM (`Ctrl+Alt+F` etc.); never auto-discover by brute force on production
4. **Experiment loop** (supervised batches):
   - Snapshot current attributes
   - Change small set (e.g. `PowerProfile`, `Turbo`, `C-States`)
   - Boot utility image; run microbench + sensor sample
   - Report delta; keep or revert
5. Approval required per batch; auto-revert on POST errors / thermal trip

## Modes

| Mode | Allowed |
|---|---|
| Triage/repair (default) | Read BIOS; fix known-bad settings |
| Optimize | Explicit enable; benchmarks required |

## Acceptance

- On lab server with Redfish BIOS attrs: one documented improvement (e.g. lower idle power or lower fan % at same load) with before/after numbers
- Rollback works after intentional bad setting
