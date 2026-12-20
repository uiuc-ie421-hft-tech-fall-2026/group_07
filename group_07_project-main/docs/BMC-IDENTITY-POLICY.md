# BMC external identity and access policy (PAR08)

`identity_policy` is a read-only PAR02 operation modelling which external authentication
providers a BMC is configured to use, plus SNMP and dynamic-DNS enablement and the
ordering of published IP access rules.

## What is modelled

- **Providers** — each external provider object under `AccountService` (LDAP,
  ActiveDirectory, RADIUS, TACACS+, OAuth2) with `provider` type, `understood`,
  `enabled` (strict boolean, never guessed) and a `server_count` — counts only, never
  the directory addresses themselves.
- **Unknown providers** — a vendor object outside the known set surfaces as
  `understood: false` with `enabled: null`. It is never interpreted as disabled:
  unrecognized does not mean off.
- **IP access rules** — `order` and `action` (`allow`/`deny`) and address family.
  Rule order survives normalization even when the BMC lists rules unordered.
- **SNMP / dynamic DNS** — `enabled` strictly boolean with a `_known` flag; an absent
  section is unknown, not disabled.

## What is never modelled

Bind credentials, shared secrets, usernames, certificates and account details. The
normalizer never copies them and the recursive PAR02 allowlist is a second boundary —
fixture tests plant secrets at multiple depths and assert they never appear.

## Status semantics

- No `AccountService` surface at all, or nothing readable in it: `unsupported` —
  never "everything off".
- Policy denial and capability absence are bounded before the driver runs, per the
  shared read adapter.

Settings with security impact beyond inventory (provider reordering, rule mutation,
certificate rotation) are out of scope and require separate owner review.
