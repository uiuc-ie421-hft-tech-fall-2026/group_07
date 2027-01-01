# BMC shared read adapter contract (PAR02)

`services/kvm-mcp/read_adapter.py` is the boundary for the modeled, read-only
BMC inventory work in PAR03–PAR10. It is not a generic request forwarder: each
read is named, policy checked, capability checked, converted by a focused
adapter, and copied through an explicit field allowlist.

## Result shape

`ReadResult.as_dict()` always returns the same top-level keys:

```json
{
  "status": "supported",
  "operation": "power_state",
  "provenance": {
    "operation": "power_state",
    "server": "x9-lab",
    "driver": "supermicro-x9",
    "source": "driver.power_state"
  },
  "observed_at": 1700000000.25,
  "fields": {"power_state": "off"},
  "reason": null,
  "missing": []
}
```

Statuses:

| Status | Meaning | Bounded reasons |
|---|---|---|
| `supported` | The read completed and every required safe field is present. | none |
| `unsupported` | The target, parser or input format does not offer the read. | `capability_absent`, `driver_unsupported`, `unsupported_format` |
| `partial` | Safe data exists, but required data is absent or an allowlisted value has the wrong type. | `missing_fields`, `malformed_fields` |
| `denied` | Local policy or BMC authorization refused the read. | `policy_denied`, `bmc_denied` |
| `unavailable` | The transport timed out/failed or the response was not the expected object shape. | `transport_timeout`, `transport_error`, `malformed_response` |

`policy_denied` and `capability_absent` are classified before the driver is
called. A focused adapter may raise `ReadFailure` when it has already reduced
a parser or format failure to one of these public status/reason pairs; its
text is still never copied. Driver error text is not copied into the result; only these bounded
reason codes are returned, so credentials or endpoint details in an exception
cannot leak through the adapter.

## Field allowlist language

Every adapter supplies an object spec:

- `True` copies one scalar leaf (`string`, number, boolean or null).
- `{name: subspec}` copies only those object keys recursively.
- `[subspec]` copies a list whose elements each match `subspec`.

Objects are never copied wholesale. An unexpected nested field is dropped even
when its parent is allowlisted. A wrong type for an allowlisted field makes
the result `partial` with `malformed_fields` rather than silently treating the
read as complete.

Example for a network adapter:

```python
allowlist = {
    "ipv4": {"address_source": True, "address": True},
    "vlan": {"enabled": True, "id": True},
    "dns": {"servers": [True]},
}
```

`required=("ipv4.address",)` then distinguishes a complete read from
`partial`/`missing_fields`. An empty list still counts as present when empty
is a valid inventory result.

## Fixture contract

Read-adapter JSON fixtures live in `tests/fixtures/read_adapter/`; focused
source fixtures such as the PAR03 XML files live beside the other parser fixtures in
`tests/fixtures/`. They must be synthetic or
scrubbed: no credentials, SNMP communities, real serial numbers, tokens or
operational network secrets. The initial files are:

- `x9-power.json` — complete synthetic X9 power-state read.
- `x10-power.json` — complete synthetic X10 power-state read.
- `unsupported-power.json` — unsupported capability; the test asserts zero
  driver invocations.
- `x9-alert-inventory.json` — PAR05 synthetic alert/PEF inventory with
  documentation/example addresses and credential/community values already
  reduced to presence metadata.

- `tests/fixtures/aten_network_config.xml` / `tests/fixtures/aten_network_ipv6.xml` — synthetic ATEN network
  inventory with documentation-only addresses, hostname, VLAN zero, unknown LAN
  mode, link state and management-port data. Unexpected credential-shaped
  attributes are parser sentinels, not secrets.
- `x509-public.pem` — public synthetic certificate for PAR07 metadata reads;
  no private key is present.
- `x10-ddns-inventory.json` — PAR19 synthetic Dynamic DNS inventory with
  documentation-only addresses and unexpected TSIG/secret-shaped fields that
  must not survive the allowlist.

Each JSON fixture names its `operation`, `server`, `driver`, `source`, raw
scrubbed input and expected safe output or expected refusal. XML/text fixtures
use synthetic documentation addresses and sentinel strings only. PAR03–PAR10
should add focused fixtures beside these rather than embedding credential-like
values in test code.

Example policy refusal:

```json
{
  "status": "denied",
  "operation": "power_state",
  "provenance": {
    "operation": "power_state",
    "server": "x9-lab",
    "driver": "supermicro-x9",
    "source": "driver.power_state"
  },
  "observed_at": 1700000000.25,
  "fields": {},
  "reason": "policy_denied",
  "missing": []
}
```
