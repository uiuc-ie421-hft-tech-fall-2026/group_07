# BMC power-supply and consumption inventory

Read-only power slice (PAR17), implemented in
`services/kvm-mcp/power_inventory.py` behind the PAR02 read boundary as
operation `power_inventory`. Offline fixture evidence only: no write, no
deployment, no Live status. Independent of the flat sensor list — neither
replaces the other.

## Model

- **supplies** — firmware id, state, health, `input_watts` / `output_watts` /
  `line_input_volts` each with an explicit `_known` flag. **A published zero
  stays numeric zero** (`output_watts: 0, output_known: true`); an unpublished
  value is `null` with `_known: false`. An inactive supply (e.g.
  `StandbyOffline`) keeps its record with `active: false` and is counted in
  `inactive_supply_count`. Serial numbers are never part of the model; the
  allowlist drops them even when a driver emits them.
- **consumption** — current `consumed_watts` plus the firmware's own aggregate
  history (`min_watts` / `max_watts` / `average_watts` over
  `interval_minutes`). The interval is preserved; the hub never re-samples or
  reinterprets it. Zero minimum is numeric zero.

## Result table (power domain)

| case | result |
|---|---|
| missing rail / wattage | `null` with `_known: false` — never zero |
| valid zero reading | numeric `0` with `_known: true` |
| inactive supply | record retained, `active: false`, counted |
| no Power surface anywhere | driver raises `unsupported` |
| Power surface with no supplies and no consumption | `unsupported` — never a supported empty inventory |
| firmware aggregate history | preserved verbatim with `interval_minutes` |

No write of any supply or power setting is implemented.
