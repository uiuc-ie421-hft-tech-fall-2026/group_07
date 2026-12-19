# Feature 8 — Memory Diagnostics & DIMM Visualization

**Science hook:** EDAC counters need a reviewed physical DIMM locator before replacement; see the [datacenter science primer](../../group_07_project-main/docs/datacenter-science.md).

**Ideas:** Go deeper on how memory tests locate a bad DIMM; if a bad **chip** on a module can be identified, explore sparing / map-out (“use the DIMM minus that chip”). Tie results into a **CAD-like machine view** with the failing slot highlighted (see also Feature 9).

## Sub-plans

| Doc | Scope |
|---|---|
| [01-how-memtest-localizes.md](01-how-memtest-localizes.md) | How tests find which DIMM/rank/chip is bad |
| [02-chip-sparing-mapout.md](02-chip-sparing-mapout.md) | ECC/Chipkill/sparing — ignore bad chip, keep DIMM |
| [03-slot-reporting-pipeline.md](03-slot-reporting-pipeline.md) | From test output → inventory → UI/agent |

## Success criteria

- [ ] Documented method to go from “memtest failed” → physical slot label (e.g. A2)
- [x] Research note on OS/firmware options to offlining pages vs whole DIMM vs chip sparing ([02-chip-sparing-mapout.md](02-chip-sparing-mapout.md), research only — no hardware capability matrix or repair tool)
- [ ] Agent playbook: run memtest image → parse → highlight slot (Feature 9 CAD)
- [ ] Clear about what is **not** possible from a Pi without BMC MCA logs
