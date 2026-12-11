# Feature 10 — BMC Deep Dive (ipmitool, Redfish, Fans)

**Science hook:** Cooling policy needs real temperature evidence and a BMC safety hand-back path; see the [datacenter science primer](../../group_05_project-main/docs/datacenter-science.md).

**Ideas:** Go deeper on **ipmitool** (local vs remote hosts), **Redfish as IPMI replacement**, schema/XML/JSON dumps for inventory; **fan control** — servers often scream fans at max on first power-on unless a “secret” / vendor key or policy is applied; expose that safely for agent/operator.

Extends [02-management-integration](../02-management-integration/).

## Sub-plans

| Doc | Scope |
|---|---|
| [01-ipmitool-remote.md](01-ipmitool-remote.md) | ipmitool against remote BMCs; sensor/SEL/user/lan |
| [02-redfish-vs-ipmi.md](02-redfish-vs-ipmi.md) | Redfish replacing IPMI; dump schemas/JSON/XML |
| [03-fans-thermal-policy.md](03-fans-thermal-policy.md) | Max-fan defaults, OEM keys, safe thermal policy API |

## Success criteria

- [ ] Scripted ipmitool + Redfish probes against lab BMC producing normalized JSON
- [ ] One-click “dump BMC inventory/schema” for debugging bad docs
- [ ] Documented fan policy: how to leave acoustic-max mode without cooking the box
- [ ] Agent may suggest fan policy but not silently disable thermal protection
