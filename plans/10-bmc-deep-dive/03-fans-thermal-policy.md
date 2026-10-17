# BMC — Fan Max-on-Boot & Thermal Policy

## Observation

Many servers, on first power application / BMC default, run **fans at 100%** until:

- A vendor utility applies a thermal table
- An OEM “secret” / service key unlocks quieter profiles
- IPMI raw / Redfish OEM actions set fan duty / zone mode
- OS loads and BMC sees “healthy” in-band agents (some platforms)

## Goals

1. Detect “fans max” state (tach sensors at ceiling + acoustic/current)
2. Discover OEM actions via Redfish dump (Feature 10.02)
3. Expose **safe** profiles: `performance` | `balanced` | `quiet` with hard temp abort
4. Agent may propose profile change; treat as medium risk (not destructive, but thermal)

## Safety

- Never disable thermal trip points
- Abort to max fans if any critical temp sensor asserts
- Audit every fan policy change
- Store OEM key material like BMC passwords (not in git)

## Research tasks

- [ ] Lab server: which Redfish OEM URIs or `ipmitool raw` change fan mode?
- [ ] Is there a documented vs undocumented key for our chassis?
- [ ] Behavior after AC power loss — does max return?

## Acceptance

- Documented procedure to leave scream-mode on lab server
- API `GET/POST /api/bmc/thermal-policy` with automatic revert-on-overtemp
