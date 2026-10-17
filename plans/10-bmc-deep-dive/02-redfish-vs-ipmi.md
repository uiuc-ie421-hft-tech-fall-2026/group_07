# BMC — Redfish Replacing IPMI (+ Schema Dumps)

## Why Redfish

- HTTPS + JSON, session auth, richer inventory (`Systems`, `Chassis`, `Managers`, `Memory`, `Processors`)
- Industry direction away from IPMI-over-LAN weaknesses
- Still keep IPMI fallback for older boards

## Dump everything (for bad/missing docs)

Mentor-relevant: when OEM docs suck, **dump the tree**.

```bash
# Redfish
curl -k -u user:pass https://bmc/redfish/v1/ | jq
# Walk / recursively (scripted) → store under /var/lib/kvm/bmc-dumps/<id>/

# Some stacks still expose XML (older CIM/Smash) — capture if present
```

Deliverable: `kvm-bmc dump` subcommand writing:

- `redfish-tree.json` (crawled)
- `memory.json`, `thermal.json`, `managers.json`
- Optional OEM XML if discovered
- Diffable across firmware versions

## Implementation

- Prefer Redfish first in `BmcClient`
- Map Redfish actions to same unified power/sensor APIs as Feature 2
- Dump triggered from UI “Support bundle”

## Acceptance

- One command/API produces a zip the agent + humans can search when figuring OEM fan URIs / memory locators
