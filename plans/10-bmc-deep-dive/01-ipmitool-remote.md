# BMC — ipmitool Local & Remote Hosts

## Usage patterns

```bash
# Remote LAN (Pi → BMC)
ipmitool -I lanplus -H <bmc-ip> -U <user> -P <pass> chassis status
ipmitool ... sensor list
ipmitool ... sel elist
ipmitool ... sdr elist
ipmitool ... user list 1
ipmitool ... lan print 1
ipmitool ... chassis power cycle
```

- **Remote hosts:** Pi always talks to BMC as a remote IPMI client (`lanplus`) on the isolated BMC NIC
- **Local:** only if we ever run tools *on* the target OS (in-band) — useful in utility images for comparison, not the primary OOB path
- Alternatives: `freeipmi` (`ipmi-sensors`, `ipmi-sel`) often nicer for scripting

## Wrap in sidecar

`kvm-bmc` should shell out or link libraries; never embed passwords on process argv in audit logs (use env/file descriptors).

## Acceptance

- `POST /api/bmc/raw` disabled by default; curated commands only
- Golden capture: sensors + SEL + chassis status → JSON fixture for UI/agent tests
