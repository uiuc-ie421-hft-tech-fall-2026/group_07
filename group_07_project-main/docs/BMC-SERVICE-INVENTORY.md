# BMC service availability and session-policy inventory

Read-only model for the service/session rows of
[IPMI-CONSOLE-PARITY-2026-12-18.md](../../plans/IPMI-CONSOLE-PARITY-2026-12-18.md).
Implemented in `services/kvm-mcp/service_inventory.py` behind the PAR02 read
boundary as operation `service_session_policy`. Offline fixture evidence only:
no input action, viewer launch, media attach or Live status.

## Model

Each service is independent — one service's state never implies another's:

| key | Redfish source | fields |
|---|---|---|
| `http` / `https` | `ManagerNetworkProtocol.HTTP/HTTPS` | `present`, `enabled`, `port` |
| `ssh` | `.SSH` | same |
| `ikvm` | `.KVMIP` | same |
| `remote_storage` | `.VirtualMedia` | same |
| `wsman` | `.WSMAN` | same |
| `snmp` | `.SNMP` (enablement/port only — never communities) | same |

Examples:

- **Disabled HTTPS with a retained port stays disabled and keeps its port**:
  `{"enabled": false, "port": 443}` — the port is configuration, not availability.
- **An absent NetworkProtocol page erases nothing**: every service reads
  `{"present": false, "enabled": null, "port": null}` and the session timeout
  reads `present: false`. Missing evidence is not evidence of absence.

## Session policy

`session.web_timeout_seconds` comes from `NetworkProtocol.SessionTimeout`
(falling back to `Manager.WebSessionTimeout`), with `source` recording which.
An absent session page cannot erase a known service setting because the models
are independent fields, not a merged blob.

## Console mouse/attach modes

`console.mouse_mode` and `console.attach_mode` are observational. Each carries
a qualification: `recognized`, `unknown_enum` or `absent`. **An unknown
enumeration yields `null` plus `unknown_enum` and grants nothing** —
`permits_input` and `permits_media_attach` are always `false` in this read
model; input, media attach and viewer launches remain governed by their own
existing authorization paths, never by inventory reads.

## Secrets boundary

The PAR02 recursive allowlist copies only the schema fields. SNMP community
strings, bind credentials and any unreviewed nested member are dropped even if
a driver emits them (regression: `snmp_community` sentinel in
`tests/fixtures/read_adapter/x10-services.json` never reaches output).

## Firmware availability

- X9 (no Redfish): unsupported — `capability_absent` / `driver_unsupported`.
- X10 and other Redfish BMCs: services and session timeout from
  `ManagerNetworkProtocol` where the firmware publishes it. Console mouse and
  attach modes are absent on standard Redfish today and read as `absent`;
  the fields exist so a future evidence-backed source can fill them without
  changing the permission invariant.
- No write of any service, timeout, mouse or attach setting is implemented.
