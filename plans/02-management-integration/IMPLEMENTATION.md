# BMC Management — Implementation Guide

## Goal

Sidecar + APIs for Redfish/IPMI: power, sensors, SEL, serial, inventory merge. GUI BMC tab + agent observation.

## Architecture decision

**`kvm-bmc` Python sidecar** (python3-redfish or plain `httpx` + optional `subprocess` ipmitool/freeipmi).

```
Browser → Caddy → kvm-web (auth) → proxy /api/bmc/* → 127.0.0.1:8002
                                      ↓
                                 kvm-bmc
                                      ↓
                              BMC LAN (eth-bmc)
```

**Locked:** browsers never reach `:8002` directly ([ARCHITECTURE.md](../ARCHITECTURE.md)).  
Do not put Redfish into mongoose C++.  
**MVP:** BMC optional — if no eth-bmc / no BMC hardware, `capabilities.bmc=false` ([BOM-AND-PORTS.md](../BOM-AND-PORTS.md), [SEMESTER-MVP.md](../SEMESTER-MVP.md) M6).

## Config

`/etc/kvm/bmc.conf` (not in git; ship `bmc.conf.example`):
```
ENABLED=1
HOST=192.168.67.10
USER=Admin
PASSWORD=...
PREFER=redfish   # redfish|ipmi
VERIFY_TLS=0     # lab default; document turning on with proper CA
POLL_INTERVAL_S=3
```

## Module layout

```
services/kvm-bmc/
  main.py
  client_redfish.py
  client_ipmi.py
  normalize.py      # → common JSON
  serial_proxy.py   # SOL → websocket via kvm-web or direct
  dump.py
  systemd/kvm-bmc.service
```

## Normalized schemas

**Power state**
```json
{ "state": "on"|"off"|"unknown", "source": "bmc"|"gpio", "raw": {} }
```

**Sensor**
```json
{ "id": "inlet", "name": "Inlet Temp", "value": 24.1, "unit": "C",
  "status": "ok"|"warn"|"crit", "locator": null }
```

**Event**
```json
{ "id": "...", "ts": "...", "severity": "ok|warn|crit", "message": "...", "raw": {} }
```

## API surface (auth required)

| Method | Path | Behavior |
|---|---|---|
| GET | `/api/bmc/health` | reachability, protocol, fw version |
| GET | `/api/power/state` | unify GPIO+BMC in kvm-web |
| POST | `/api/power` | JSON body per API-CATALOG; empty body = legacy pulse |
| GET | `/api/bmc/sensors` | latest cache |
| GET | `/api/bmc/events` | SEL/LogServices |
| GET | `/api/inventory` | merged |
| POST | `/api/inventory/report` | from utility image (boot-net token) |
| POST | `/api/bmc/dump` | zip support bundle |
| WS | `/ws/telemetry` | sensor push |
| WS | `/ws/serial` | SOL bytes |

## Unified power in kvm-web

Extend existing `/api/power` in `main.cpp` **or** move power orchestration to a small gateway:

```
auto → if bmc healthy use bmc else gpio
always audit {via, action, user}
```

GPIO path remains for non-BMC boards (Feature 3).

## Serial console

1. Prefer Redfish SerialInterfaces / IPMI SOL
2. `kvm-bmc` opens SOL; bridges to WS
3. Frontend xterm.js (Feature 13)

## Inventory merge algorithm

1. Key = BMC product serial || board serial || inventory UUID
2. Redfish Memory/Processors overwrite SMBIOS fields when both present
3. Utility image POST fills gaps (`dmidecode` JSON)
4. Write `/var/lib/kvm/inventory/<id>.json`

## Implementation steps

1. eth-bmc networkd config (static), cable to BMC port
2. Manual `curl` Redfish / `ipmitool` prove-out → save fixtures
3. Scaffold sidecar + health + power
4. Sensors poll loop + WS
5. SEL fetch
6. Proxy through auth
7. GUI BMC tab
8. Dump command
9. Inventory boot script in Alpine image

## Test plan

- Power cycle via BMC; confirm host state
- Pull BMC cable → health fails; power `via=auto` falls back GPIO
- Sensor values change under load
- SOL echo test
- Inventory idempotent re-run

## Security

- BMC creds only on Pi filesystem
- BMC subnet not routed to WG clients
- Rate-limit power API
