# Memory Diagnostics — Implementation Guide

## Goal

Pipeline from memtest/MCE/SEL → structured `MemoryFinding` → GUI CAD highlight + agent triage priors. Research chip-sparing capabilities per platform; don’t fake chip map-out.

## Components

1. **Collectors**
   - Memtest result capture (serial log / OCR / manual form MVP)
   - Linux utility: `rasdaemon`, `edac-util`, `dmesg` parser script in Alpine image
   - BMC SEL filter for memory events (Feature 2/10)
2. **Mapper** `addr_or_event → slot_label` using inventory + optional decode tables
3. **API** ingest/latest
4. **UI** CAD + diagnostics page (Feature 13/9)
5. **Agent** priors when findings fresh

## Mapper data

Per machine model file `/etc/kvm/memory-maps/<model>.yaml`:

```yaml
model: supermicro-x10
# optional address ranges if known
slots:
  - locator: DIMM_A1
    silk: A1
  - locator: DIMM_A2
    silk: A2
```

If only SEL says `CPU0_DIMM_A2`, trust BMC locator string — highest priority.

## APIs

```
POST /api/diagnostics/memory
GET  /api/diagnostics/memory/latest
GET  /api/diagnostics/memory/history
```

Body = MemoryFinding schema (`03-slot-reporting-pipeline.md`).

## Memtest automation path

1. Catalog image `memtest86+`
2. Agent/human selects + reboot
3. MVP: human presses “Fail slot A2” in UI after reading screen
4. P1: OCR parse memtest summary
5. P2: serial redirect if available

## Chip sparing research deliverable

Fill table in `02-chip-sparing-mapout.md` for lab server:

- ECC mode
- PPR available?
- Redfish action to disable DIMM?
- Linux page offline only?

Agent playbook `memory_replace_recommend.yaml` — never claims chip-repair unless platform action verified.

## Test plan

- Inject finding via API → CAD turns red
- Clear finding → CAD resets
- Triage session includes memory hypothesis when finding present

## Order

Inventory locators → API+CAD → manual form → SEL parse → memtest OCR → sparing research note
