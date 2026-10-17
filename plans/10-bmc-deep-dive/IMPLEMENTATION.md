# BMC Deep Dive — Implementation Guide

## Goal

Operationalize ipmitool/Redfish for real OEMs: remote probing, schema dumps, fan thermal policy. Feeds bad-docs workflows and agent.

## WP1 — Probe toolkit

Ship `scripts/bmc_probe.sh`:

```bash
# usage: bmc_probe.sh <host> <user> <pass>
ipmitool -I lanplus -H "$H" -U "$U" -P "$P" chassis status
ipmitool ... sensor list
ipmitool ... sel elist
curl -k -u "$U:$P" "https://$H/redfish/v1/" 
```

Store sanitized fixtures under `testdata/bmc/<vendor>/` (no passwords).

## WP2 — Redfish crawler

`kvm-bmc dump`:

1. BFS from `/redfish/v1` following `@odata.id`
2. Cap depth/pages; skip huge binary log downloads by default
3. Write `redfish-tree.json`, sliced resources, optional OEM XML if `Content-Type` matches
4. Zip → `/var/lib/kvm/bmc-dumps/<timestamp>.zip`
5. GUI button “Download BMC dump”

## WP3 — Fan / thermal policy

1. From dump, identify OEM fan URIs (document per vendor in `docs/bmc/<vendor>-fans.md`)
2. Implement profiles in `thermal_policy.py`:
   - `max` (default scream)
   - `balanced`
   - `quiet`
3. Watchdog thread: if any temp `crit`, force `max` and alert
4. API `GET/POST /api/bmc/thermal-policy`
5. Audit all changes
6. Secret OEM keys in `/etc/kvm/oem-keys.conf` (chmod 600)

## WP4 — ipmitool curated allowlist

Do **not** expose raw `ipmitool` to browser. Allowlist:

- chassis status/power
- sensor list
- sel list
- known fan raw commands per vendor (versioned)

## Test plan

- Dump zip opens; contains Systems/Chassis
- Quiet profile reduces fan RPM without thermal trip under idle
- Kill kvm-bmc mid-quiet → fail-safe documented (BMC may keep last policy — note OEM behavior)

## Order

Probe fixtures → crawler → GUI download → fan research on lab box → policy API → agent suggestion only
