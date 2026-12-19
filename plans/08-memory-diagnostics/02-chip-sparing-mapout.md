# Memory — Bad Chip Identification & Sparing

> **Status: Research only (R1).** Cross-checked against the reviewed diagnostic workflow on 2026-12-19 UTC (`OPT04`, [#78](https://github.com/ShadoHax/ie421fa26/issues/78)). This document specifies no repair tool, no automated remediation, and no platform compatibility claim.

## Idea

Once you know which DIMM is bad, can you identify the bad **chip** and continue using the module minus that chip?

## Remediation categories (kept separate)

| Category | Mechanism | Layer / owner | Scope | Supported by this hub? |
|---|---|---|---|---|
| **Error masking (not repair)** | ECC SECDED | CPU / memory controller | Corrects 1-bit errors and detects 2-bit errors; does not remove a chip | Read/report only (via BMC/SEL/EDAC when exposed) |
| **Platform-only sparing** | Chipkill / SDDC, rank spare, DIMM spare | Server chipset / firmware | Tolerates device failure or fails over to a spare rank/DIMM | No — read-only evidence only; no platform spare controls |
| **Firmware repair** | Post-package repair (PPR, hard/soft) | DDR4/5 DRAM + BIOS | Replaces failing **rows** using spare rows — not a whole chip | No — no PPR trigger or agent tool exists |
| **OS page offlining** | Linux `memory_failure`, soft offlining | Target OS kernel | Retires affected memory pages — not chip-granular | No — no OS page-offlining command or agent tool exists |
| **Whole-DIMM isolation / replacement** | Disable DIMM in BIOS; physical FRU swap | Firmware / operator | Whole module offlined or physically replaced | Advisory only — operator confirms and acts |

True "map out one chip and keep using the rest" is **platform firmware / memory controller** territory, not something userspace on the hub can implement.

## Cross-check against the reviewed diagnostic workflow

Verified against `main` at `f1a5f59`:

- [`services/kvm-mcp/memtest.py`](../../group_07_project-main/services/kvm-mcp/memtest.py) (`analyze`, `draft`) strips ANSI sequences, requires an explicit nonzero error count or failing address, rejects malformed error counts, conflicting `0` counts, ambiguous locator lines, multiple locators, and placeholder locators (`unknown`, `none`, `unavailable`), and never infers a physical slot from a failing address. `draft` requires a matching `machine_id` and exactly one `source_locator` match in the reviewed component map (`confidence: 0.5`).
- [`services/kvm-mcp/server.py`](../../group_07_project-main/services/kvm-mcp/server.py) exposes only the read-only `analyze_memtest` tool (`readOnlyHint: True`, `destructiveHint: False`). Zero tools reference `sparing`, `run_ppr`, `ppr`, `offline_page`, `disable_dimm`, `chipkill`, `memory_failure`, or `MemoryDomain`.
- [`web/memtest.js`](../../group_07_project-main/web/memtest.js) calls `POST /hub/api/memtest` and prompts with `window.confirm` before populating the unsaved Diagnose finding form (`memory-finding-form`). It saves nothing automatically and triggers no repair action.
- Note: the draft schema in [03-slot-reporting-pipeline.md](03-slot-reporting-pipeline.md) shows an illustrative `"actionable": ["reseat", "run_ppr", "replace"]` list. That field is draft-only; `memtest.py` emits no `run_ppr` recommendation and no PPR tool exists.

## Evidence ladder

| Level | Evidence present | Highest justified conclusion | Classification |
|---|---|---|---|
| 1. Address-only / no MCA data | Failing address or error count only (`locator: None`) | Unlocalized memory fault; collect EDAC/SEL/memtest data for this exact target and run | Diagnostic only |
| 2. Unreviewed or ambiguous locator | Missing, malformed, placeholder, or multiple locators, or unmapped/duplicate rank/slot | Cannot identify a slot; human must inspect original logs and board mapping | Diagnostic only |
| 3. Exact reviewed slot | Single explicit locator matching exactly one entry in a reviewed component map for the same `machine_id` | Draft finding pointing to that slot label (`confidence: 0.5`) for operator review; supports **reseat or whole-DIMM replacement review**, never chip identification | Requires qualified reviewer before action |
| 4. Rank / bank / DRAM device | Vendor ECC syndrome decoding, Chipkill/MCA bank logs, or platform-documented PPR events tied to a specific board and firmware revision | Candidate rank/bank/device hypothesis only if vendor documentation proves the decoding for that exact hardware | Requires qualified reviewer + vendor evidence |

### Worked boundary examples (no inferred chip or repair command)

| Example input | `memtest.analyze` / `draft` outcome | Highest justified conclusion | Permitted agent repair command |
|---|---|---|---|
| **No MCA data / address-only** (`Errors: 4`, `Failing Address: 0xABCDEF`, no locator) | `locator: None`; `draft: None` | Unlocalized error; check EDAC or BMC SEL for the same target and run | None |
| **Ambiguous rank / locator** (`DIMM: CPU0_A1` plus `Second locator: B2`, or malformed/conflicting count) | `locator: None`; `draft: None` | Ambiguous evidence; review the raw transcript before assigning a slot | None |
| **Exact reviewed locator** (`DIMM: CPU0_A1` matching one reviewed `source_locator` for `slot_label: A1`) | `locator: "CPU0_A1"`; draft `slot_label: "A1"`, `confidence: 0.5` | Operator-reviewed slot candidate for reseat/replacement planning; **no chip ID, no rank/row claim, no sparing action** | None |

## R1 limits and evidence required to revisit

R1 stays **research only**. Reopening any automated or semi-automated remediation would require **all** of the following as separately reviewed issues:

1. **Exact board/platform proof:** documented ECC mode (SECDED vs Chipkill/SDDC), rank-sparing/PPR support, and BMC/Redfish exposure (`SEL`, `Memory`, or `MemoryDomain`) on a named target board and firmware revision (not inferred from generic specs).
2. **Reviewed component map:** a real, reviewed board map installed and verified under [W09](../MANUAL-CHECKLIST-2026-12-19.md) so slot labels rest on physical provenance rather than synthetic fixtures.
3. **OS/firmware observability:** verified `rasdaemon` / EDAC / MCE output for corrected vs uncorrected errors tied to the exact DIMM locator and `machine_id`, with non-destructive fault evidence.
4. **Separate safety design and approval:** an explicit owner decision, rollback/recovery path, and approval-gated action contract keeping unsupported repair commands out of autonomous agent tools.

## Research tasks (unperformed)

- [ ] On lab server: confirm which ECC mode (Chipkill/SDDC?) is active and whether PPR events appear in SEL/Redfish
- [ ] Check whether Redfish or BIOS setup exposes PPR or slot-disable options on the target firmware
- [ ] Confirm what Linux (`rasdaemon` / EDAC) reports for corrected vs uncorrected errors per DIMM locator

## Acceptance (for R1 research)

- Evidence ladder, remediation separation, and `memtest.py`/`server.py`/`web/memtest.js` cross-check completed with zero repair commands or tools added (2026-12-19 UTC, [#78](https://github.com/ShadoHax/ie421fa26/issues/78))
- Hardware capability matrix (correct / spare / must-replace) remains **open** until target-side evidence above is collected
- Agent workflow stops at an operator-reviewed draft slot finding (no automated chip ID, PPR, page offlining, or DIMM disable)
