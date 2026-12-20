# BMC clock and event-destination inventory (PAR04)

`services/kvm-mcp/clock_inventory.py` models three independent read-only BMC
families behind the PAR02 read boundary:

- `clock`: the BMC's own `DateTime` text, its explicit offset, and a UTC instant
  only when the offset is unambiguous.
- `ntp`: whether the firmware exposes NTP state, whether it is enabled, and how
  many servers are configured.
- `syslog`: enablement and bounded destination summaries for BMC-native event
  forwarding.

The adapter never writes clock, NTP or syslog settings.

## Clock interpretation

The BMC local clock is preserved exactly as reported. `utc_instant` is present
only when the local time either carries the same offset as `DateTimeOffset` or
can be combined with one valid explicit offset:

| BMC wall time | Offset | UTC result | Qualification |
|---|---:|---|---|
| `2026-11-21T12:00:00` | `+02:00` | `2026-11-21T10:00:00Z` | `normalized` |
| `2026-11-21T12:00:00` | `+00:00` | `2026-11-21T12:00:00Z` | `normalized` |
| `2026-11-21T12:00:00` | absent | none | `unqualified` |
| embedded `+00:00` | `+02:00` | none | `conflicting_offset` |

`clock_skew_seconds` is BMC UTC time minus the observer's time at the read;
positive means the BMC clock is ahead. It is only calculated for a normalized
instant. A missing zone therefore does not become UTC, and conflicting firmware
flags do not silently choose one answer.

For event correlation, sort across machines only by `utc_instant` when
`qualification` is `normalized`. Otherwise keep the local clock beside the
observer's `observed_at` provenance and treat ordering as approximate. NTP
disabled or absent does not erase the measured BMC clock: it only means the
read cannot explain how that clock is maintained.

## Destinations and restricted detail

The general result contains no NTP server or syslog endpoint text:

```json
{
  "ntp": {"present": true, "enabled": true, "server_count": 1},
  "syslog": {
    "present": true,
    "enabled": true,
    "destination_count": 1,
    "destinations": [{"index": 1, "enabled": true}],
    "inconsistent_flags": false
  }
}
```

Only a caller that explicitly asks for the restricted view receives bounded
endpoint fields (`address`, numeric `port`, `protocol`, and NTP server names).
Credential-shaped or unreviewed nested fields are outside the schema and are
dropped by the shared read adapter. Disabled syslog with an enabled child slot
is preserved as `inconsistent_flags` rather than normalized into a definite
state; empty destination lists remain empty instead of unknown.

## Availability by generation

| BMC/driver family | Current availability |
|---|---|
| Supermicro X9 without Redfish | `unsupported`: generic IPMI has no standard clock/NTP/syslog inventory read in this model. |
| Supermicro X10 or another IPMI BMC with a Redfish client | Uses the Redfish Manager and NetworkProtocol resources when present; missing properties stay unknown or make the shared read partial. |
| Redfish-only BMC | Same Redfish read. Syslog detail requires an explicit modeled `Syslog` object on the Manager or EventService; absent firmware support is represented as absent, not disabled. |

The fixture uses documentation-range addresses only. No fixture contains real
certificates, credentials, hostnames or operational destination endpoints.
