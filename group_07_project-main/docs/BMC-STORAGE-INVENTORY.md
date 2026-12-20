# BMC storage and RAID inventory

Read-only storage slice (PAR16), implemented in
`services/kvm-mcp/storage_inventory.py` behind the PAR02 read boundary as
operation `storage_inventory`. Offline fixture evidence only: no write, no
deployment, no Live status. **This is the BMC's own view — it is never joined
to the hub's host SMART data, by label or otherwise.**

## Model

Three independent families, each record preserving firmware identity, original
units and the source resource path:

- **controllers** — `controller_id`, health/state, `speed_gbps`, durable name,
  firmware version. Simple BMCs where the Storage resource *is* the controller
  still produce exactly one controller record.
- **volumes** — `volume_id`, RAID type, state, `capacity_bytes`. **Zero bytes is
  a real published capacity** (`capacity_known: true`); a missing capacity is
  `null` with `capacity_known: false` — never zero.
- **drives** — `drive_id`, protocol/media, capacity, `state`. **An inactive
  drive keeps its record** with `active: false` (e.g. `StandbyOffline`);
  absence means no record at all. `inactive_drive_count` makes the distinction
  visible at the summary level.

## Result table (storage domain)

| case | result |
|---|---|
| missing controller / no Storage link anywhere | driver raises `unsupported` — never an empty "supported" inventory |
| empty Storage collection (`Members: []`) | honest empty inventory: counts zero, families empty |
| valid zero capacity | `capacity_bytes: 0`, `capacity_known: true` |
| inactive drive (`StandbyOffline`) | record retained, `active: false`, counted in `inactive_drive_count` |
| unreviewed members (backplane keys, serials) | dropped by the recursive allowlist even when a driver emits them |

No write of any controller, volume or drive setting is implemented.
