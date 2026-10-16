# BMC — Connectivity & Power Control

## Problem

GPIO power works on the lab desktop board but does not scale to server-class machines and cannot read chassis power state reliably. BMC is the standard OOB power path.

## Approach

### Hardware / network

- Pi `eth-bmc` ↔ BMC management port (isolated VLAN or direct cable)
- Credentials in `config/bmc.conf` (host, user, pass/token, preferred protocol) — **never** commit secrets; ship `.example`
- Firewall: BMC subnet only reachable from Pi, not from uplink browser clients directly

### Software stack

```
Web / Agent
    │
kvm-web API  (/api/bmc/*)
    │
BmcClient (C++ or small Go/Python sidecar)
    ├── Redfish (HTTPS JSON)
    └── IPMI 2.0 (lanplus)
```

**Recommendation:** Implement BMC as a **sidecar** (`kvm-bmc`) talking Redfish/IPMI, with `kvm-web` proxing JSON. Keeps mongoose C++ core smaller and makes library deps (OpenSSL, freeipmi) easier to manage on Pi OS.

### Power API (unify with GPIO)

| Action | GPIO today | BMC |
|---|---|---|
| Power pulse | `/api/power` | `POST /api/power` with `{"via":"bmc","action":"on\|off\|cycle\|reset"}` |
| State | none | `GET /api/power/state` → `on\|off\|unknown` |

Default policy: prefer BMC when configured; fall back to GPIO. Always audit which path was used.

### Phases

1. Config + connectivity check (`GET /api/bmc/health`)
2. Power on/off/cycle/reset + state read
3. Wire UI power button to unified API (show source badge: BMC vs GPIO)

### Acceptance

- Power cycle a server via BMC from the browser
- Disconnect BMC → graceful error + optional GPIO fallback
- Credentials not logged in plaintext
