# BMC KCS-control and SSDP inventory

Read-only model for the KCS-control and SSDP rows of
[IPMI-CONSOLE-PARITY-2026-12-18.md](../../plans/IPMI-CONSOLE-PARITY-2026-12-18.md).
Implemented in `services/kvm-mcp/kcs_ssdp_inventory.py` behind the PAR02 read
boundary as operations `kcs_control` and `ssdp_state`. Offline fixture evidence
only: no input action, viewer launch, media attach or Live status.

## KCS control

KCS control is read through the **standard IPMI** commands, not a vendor web
page: Get Channel Info (App/42h) and Get Channel Access (App/41h) on the fixed
system-interface channel `0x0f`. Exactly three read-only raw commands are
issued; there is no write path.

| key | source | meaning |
|---|---|---|
| `channel`, `medium`, `protocol` | Get Channel Info | must be `system_interface` / `kcs` or the inventory is unsupported — a LAN channel is never mislabeled as KCS |
| `session_support`, `active_session_count`, `protocol_vendor_id` | Get Channel Info | published as-is with the numeric code alongside |
| `volatile` / `nonvolatile` | Get Channel Access with selector `0x80` / `0x40` | the two generations stay independent; neither is copied over the other |

Each access generation carries:

| field | notes |
|---|---|
| `access_mode` (+ `_code`, `_qualification`) | `disabled` / `pre_boot_only` / `always_available` / `shared`; unknown codes are `null` + `unknown_enum` |
| `alerting_disabled`, `per_message_authentication_disabled`, `user_level_authentication_disabled` | the standard disable bits, named exactly as the command defines them — no hidden inversion |
| `privilege_limit` (+ `_code`, `_qualification`) | standard `callback`/`user`/`operator`/`administrator`/`oem`; code 15 is Supermicro's documented KCS-disable extension and is reported as `no_access` qualified `vendor_extension`, never silently treated as a standard privilege |

Examples:

- **One missing access generation erases nothing**: if the volatile read is
  unsupported, `volatile.present` is `false` with null fields and
  `source_errors.volatile` records why, while the non-volatile generation keeps
  its real values. Missing evidence is not evidence of absence.
- **Both generations unreadable is unsupported**, not "disabled": when every
  channel-access read fails the inventory raises `unsupported`/`failed` rather
  than inventing a privilege limit.
- **Malformed replies are rejected**: a short or long Get Channel Info/Access
  response is a parse error, never padded into a plausible channel.

## SSDP state

SSDP state comes from the standard Redfish `ManagerNetworkProtocol.SSDP`
object, which matches the enable/port/multicast-interval/TTL/IPv6-scope
surface documented on ATEN-based Supermicro BMCs.

| key | Redfish source | notes |
|---|---|---|
| `enabled` | `SSDP.ProtocolEnabled` | boolean false is a real published value — never null |
| `port` | `SSDP.Port` | 0–65535; numeric zero stays zero |
| `notify_ttl` | `SSDP.NotifyTTL` | 0–255 |
| `notify_multicast_interval_seconds` | `SSDP.NotifyMulticastIntervalSeconds` | zero is a real value (Redfish defines it as disabling NOTIFY transmissions) |
| `notify_ipv6_scope` (+ `_qualification`) | `SSDP.NotifyIPv6Scope` | `link` / `site` / `organization`; unknown strings are `null` + `unknown_enum` |

Examples:

- **An absent SSDP member is unsupported, not disabled**: a NetworkProtocol
  resource without an `SSDP` object raises `unsupported`; nothing is reported
  as enabled `false`.
- **An absent NetworkProtocol page erases nothing**: the read is `unsupported`
  rather than a fabricated disabled state.
- No vendor web page is assumed. If a future evidence-backed ATEN surface is
  confirmed it can be added as a fallback source without changing the model.

## Secrets boundary

The PAR02 recursive allowlist copies only the schema fields above. Any
unreviewed member a driver emits — nested credentials, community strings,
tokens — is dropped before output (regression: the `fixture-secret` sentinel
embedded in `tests/test_kcs_ssdp_inventory.py` never reaches output or error
text).

## Firmware availability

- X9 (no Redfish): `kcs_control` is available (standard IPMI channel reads);
  `ssdp_state` is unsupported — `capability_absent` / `driver_unsupported`.
- X10 and other Redfish BMCs: both inventories are available; SSDP fields
  depend on what the firmware publishes in `ManagerNetworkProtocol`.
- The X11-era web "KCS Control" page documented in Supermicro's X11 manual is
  not used: the standard IPMI channel reads cover the same semantic surface on
  every IPMI BMC, and no evidence-backed X9/X10 web page was found in the
  REDFISH_X10_391 or SMT_X11 firmware images.
- No write of any KCS-access or SSDP setting is implemented.
