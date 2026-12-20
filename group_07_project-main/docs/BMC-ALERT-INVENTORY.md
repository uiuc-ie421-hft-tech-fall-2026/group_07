# BMC-native alert and PEF inventory (PAR05)

`services/kvm-mcp/alert_inventory.py` models the alert configuration owned by
the BMC itself. It is intentionally separate from `services/kvm-monitor`'s
notification path: the hub monitor can notify operators, while this inventory
describes configuration stored on the board. The model is read-only inventory;
it has no test-alert, send, power, reset or policy-edit operation.

## Sources and separation

The generic IPMI read uses only these read commands:

- `pef info` and `pef status` for capabilities, PEF/event-message
  enablement and global action enablement (status action bits are not the
  capability bits);
- `lan alert print <channel>` for LAN alert destination slots;
- `pef policy list` for alert policy table entries;
- `pef filter list` for platform event filter entries.

On web-enabled Supermicro ATEN targets, `aten_web.alert_inventory` additionally
reads `CONFIG_INFO.XML` and `ALERT_INFO.XML` through `/cgi/ipmi.cgi`. The first
carries the SMTP service fields; the second carries the board's 16 alert slots.
The implementation never posts to `send_test_alert.cgi`, `config_alert.cgi` or
`config_smtp.cgi`. If one optional read form is absent or malformed, the other
form and the IPMI inventory remain available and the failure is reduced to a
bounded source-error kind.

Every result is labelled `inventory_source: bmc-native`, `delivery:
inventory-only`, and `hub_monitor_notifications: separate`. These are not hub
notifications and cannot deliver one.

## Model

The three principal lists are keyed by their native slot numbers:

- `destinations`: LAN alert slots, merged with same-slot ATEN alert-table
  detail where available. Empty slots stay present as empty records rather
  than being guessed or removed. ATEN detail includes severity/enablement,
  PET IP, e-mail destination and presence booleans for subject/message/sender.
- `policies`: PEF policy table entries, including policy-set number, rule,
  channel/medium, destination metadata and enablement when the firmware reports
  it. A PET community string is never copied; only `community_present` remains.
  Non-LAN serial/TAP/PPP destination detail is likewise not copied, because it
  can contain dial strings or account data; those rows are partial.
- `filters`: PEF event-filter entries, including sensor/event matching data,
  severity, action metadata and the referenced policy set.

Actions are information only. They all carry `inert: true`. Power-off, reset,
power-cycle and diagnostic-interrupt are marked destructive; OEM-defined or
unrecognised action bits keep unknown/uncertain destructive metadata rather
than being treated as safe defaults.

## Reference resolution and ambiguity

Filter-to-policy references are resolved by policy-set number for filters that
include an alert action. A filter whose policy set has no enabled policy is
unresolved and marked partial; power/reset/OEM-only filters have no alert
policy reference to resolve.

Policy-to-destination references are ambiguous in upstream `ipmitool` output:
`pef policy list` prints destination type/address metadata but not the explicit
LAN destination selector. The inventory therefore resolves a policy only when
its non-empty IP and MAC metadata match exactly one configured destination slot
on the same channel, with no conflicting destination type. Missing addresses,
cross-channel matches and type conflicts are not evidence of a reference: zero
matches are unresolved and multiple matches are ambiguous. This ambiguity is
preserved in `ambiguities` instead of being hidden by a guessed slot.

Upstream compact `pef status` output collapses control and action flag columns
when their bits are unset; it does not preserve empty placeholder columns. The
parser therefore classifies trailing labels by the upstream control/action
vocabulary rather than by fixed column position. Unknown trailing labels remain
inert unknown action metadata because compact output cannot prove which column
they came from.

Upstream compact filter output is also lossy for action bits: it prints only
known action labels. An unknown bit alone leaves an empty action field and is
partial, but an unknown bit beside a known action cannot be distinguished from
the known action alone. Some firmware or tool variants may print a hexadecimal
token instead; those tokens are retained as unknown inert action metadata. The
limitation is recorded in `ambiguities` rather than treated as proof that no
unknown bit exists.

Other partial records are explicit: duplicate slot IDs are retained and marked
`duplicate`, unknown severity/action bits stay unknown, unresolved references
are marked, and malformed optional sources appear only as bounded
`source_errors` kinds.

## SMTP state and redaction

ATEN `SERVICE` SMTP state includes the server, valid port and SSL enablement. `MAIL_USR` and `MAIL_PWD` are never returned; only `username_present` and
`password_present` booleans remain. The sender, subject and message content are
likewise reduced to presence booleans in the alert slots. The parser validates
port range but does not infer a missing port.

`adapt_alert_inventory` passes the model through the PAR02 read-adapter
allowlist. Secret-shaped extra keys such as a password or community value are
outside the schema and cannot reach the adapted result.

## Firmware availability

The IPMI PEF and LAN-alert commands are standard but optional; firmware may
support only a subset, and table sizes vary. The ATEN XML field names are taken
from the Supermicro/ATEN X9-era web pages (`CONFIG_INFO.XML` `SERVICE` and
`ALERT_INFO.XML` `PET`/`SMTP`/`SEVERITY`). X10-era firmware can differ, so
unknown or absent fields remain null rather than generation-specific guesses.
This is offline fixture coverage only; no live BMC alert behavior or delivery
is claimed.
