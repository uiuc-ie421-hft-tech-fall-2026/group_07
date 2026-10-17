# Connectivity — 5G Fallback & WireGuard

## Problem

Site network outages are a listed dispatch reason. Carriers use CGNAT, so the Pi cannot accept inbound connections on 5G without a relay. Outbound WireGuard to a VPS fixes reachability.

## Approach

```
Engineer browser ──► WireGuard VPS (public) ──► Pi (WG client)
                              ▲
                     site Ethernet (preferred)
                              ▲
                     5G modem (failover)
```

### Phases

1. **Modem bring-up** (USB 5G / LTE modem)
   - `ModemManager` + `mmcli` or vendor QMI
   - Team experience exists (prior LTE modem work) — reuse patterns
   - Interface `wwan0`; metric higher than Ethernet so Ethernet wins when present

2. **WireGuard**
   - Pi as client; VPS as server with `AllowedIPs` for management overlay
   - `wg-quick` unit; keys in `/etc/wireguard/` (not in git)
   - Optional: expose only reverse proxy port on WG IP

3. **Failover**
   - `networkd` / policy routing: detect uplink loss (ping WG endpoint or gateway)
   - Prefer Ethernet path for WG when both up (lower latency — measure for eval)
   - Status API: `GET /api/uplink` → `{active: "eth"|"wwan", rtt_ms: ...}`

4. **Eval metrics**
   - HID/video latency Ethernet vs 5G
   - Time to recover tunnel after Ethernet unplug

### Acceptance

- Unplug site Ethernet → tunnel re-establishes over 5G &lt; 60s
- Dashboard usable (video may degrade; document expected bitrate caps)
- Replug Ethernet → traffic returns to Ethernet without manual WG restart
