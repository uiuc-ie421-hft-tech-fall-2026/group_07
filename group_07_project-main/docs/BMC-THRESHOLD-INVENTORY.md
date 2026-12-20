# BMC sensor-threshold inventory

Read-only threshold slice of PAR09, implemented in
`services/kvm-mcp/threshold_inventory.py` behind the PAR02 read boundary as
operation `sensor_thresholds`. Offline fixture evidence only: no write, no
deployment, no Live status.

## Model

Every threshold is its own record — the measured reading never replaces it:

| field | meaning |
|---|---|
| `sensor_id` / `sensor_name` | firmware identity (`Id`/`MemberId` on the Sensors collection; `MemberId`/`Name` on legacy Thermal/Power) |
| `kind` | stable threshold kind: `upper_non_critical`, `upper_critical`, `upper_non_recoverable`, `lower_non_critical`, `lower_critical`, `lower_non_recoverable` |
| `present` / `value` | a valid **zero stays numeric zero** (`present: true, value: 0`); a missing threshold is `present: false, value: null` — never zero |
| `unit` | the sensor's own published unit, unchanged (`degrees C`, `Cel`, `RPM`, `Volts`) |
| `source` | the surface the record came from (`Chassis/Sensors/Thresholds` or `Chassis/<Section>`) |
| `firmware_time` | whatever original timestamp the firmware publishes (`ReadingTime`, `ReadingDateTime`, `Created`, `Timestamp`), else null — no synthesized time |
| `measured_value` | the sensor reading at collection time, for orientation only |

## Result table (thresholds domain)

| case | result |
|---|---|
| missing threshold | `present: false`, `value: null`; excluded from `present_count` |
| valid zero threshold | `present: true`, `value: 0`; counted in `zero_count` |
| newer Sensors collection | records keyed by `Id`, unit from `ReadingUnits`, source `Chassis/Sensors` |
| legacy Thermal/Power | flat `Upper/LowerThreshold*` fields mapped onto the same kinds, per-section source |
| no sensor surface at all | driver raises `unsupported`; the adapter never reports an empty inventory as supported |

Storage/RAID, PMBus power detail and POST sequences are explicitly out of this
slice; they are filed as separate rows. BMC storage remains separate from hub
SMART — nothing here joins them.
