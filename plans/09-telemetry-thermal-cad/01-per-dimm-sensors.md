# Telemetry — Per-DIMM / Fine-Grained Sensors

## Problem

Chassis “inlet temp” is too coarse for “which DIMM is overheating / failing.” Need sensor inventory at FRU granularity.

## Sources

| Source | Granularity |
|---|---|
| Redfish `Thermal` / `Temperatures` / `MemoryMetrics` | Often per-DIMM on servers |
| IPMI SDR | Named sensors (`DIMM_A1_Temp`, …) — scrape with freeipmi/ipmitool |
| Utility image | `lm-sensors` rarely sees DIMM SPD thermal sensors without BMC |
| Thermal camera | Spatial heat, not named slots — correlate visually with CAD |

## Implementation

- Extend Feature 2 normalizer to keep **sensor → FRU locator** mapping
- UI table sorted by temp; warn thresholds from Redfish status or static config
- Feed agent triage: “A2 is 15°C hotter than peers”

## Acceptance

- On server BMC: show ≥1 sensor clearly tied to a DIMM locator
- If BMC lacks per-DIMM: degrade to channel/CPU sensors + camera
