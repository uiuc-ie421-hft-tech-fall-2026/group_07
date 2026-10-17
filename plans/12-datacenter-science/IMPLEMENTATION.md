# Datacenter Science — Implementation Guide (Docs Deliverable)

## Goal

Produce citable primer content that justifies engineering choices — not runtime code.

## Deliverables

| Artifact | Path (when authored) |
|---|---|
| Primer | `docs/datacenter-science.md` |
| Bibliography | `docs/references.md` |
| Feature↔phenomenon map | section in primer |
| Eval interpretation notes | `docs/eval-methodology.md` |

## Writing tasks

1. Downtime / truck-roll economics (update figures; cite)
2. Thermal envelopes & fan behavior at cold boot
3. Memory failure science (FIT, ECC, DIMM as FRU)
4. OOB management taxonomy (BMC vs KVM vs our device)
5. Netboot mode physics (RAM vs NFS vs iSCSI under loss)
6. Human factors: wrong-FRU replacement cost → CAD highlight

## Process

- Assign 1 owner; 2–4 page primer max for readability
- Link from root README and final report
- Each major feature README “Motivation” blurb links here

## Acceptance

- Primer merged; every Feature 1–13 README has a one-line “science hook” pointing to it
