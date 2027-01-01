# Uplink failover (S5): WireGuard over the LAN, or over 5G

The hub reaches the outside world through a WireGuard tunnel to a VPS
(`plans/04-connectivity-security-interface/02-5g-wireguard.md`). `kvm-uplink`
(`scripts/uplink_failover.py`) keeps that tunnel up when the site LAN fails by moving **one host
route**, the endpoint's `/32`, between the LAN and the 5G modem. WireGuard sends to its endpoint by
the routing table, so the next keepalive leaves by the other uplink, and the VPS follows the new
source address by itself. Nothing restarts: not `wg-quick`, not the modem, not the hub.

## The rule

Every `INTERVAL_S` seconds it pings `PROBE` (the endpoint, by default) once out of each uplink,
`ping -I <iface>`, whichever carries the route now.

- **On the LAN:** `FAIL_AFTER` misses in a row from the LAN move the route to the modem, if the
  modem answers. When neither answers, nothing moves.
- **On the modem:** `RECOVER_AFTER` answers in a row from the LAN move it back.
- **At start, or after someone changes the route by hand:** it takes the LAN if it answers, else
  the modem.
- **At stop (`SIGTERM` / `SIGINT`):** if the route is on the modem, it probes the LAN once and moves
  the route back to the LAN only if the LAN answers. During a live LAN outage, stopping or
  restarting the service leaves the route on the modem so traffic is not moved onto a dead link.

WireGuard handshake evidence qualifies health after that path choice; it does not itself move the
route. A dead peer is common to both uplinks, so treating it as a path failure by itself would only
flap the one host route. The route goes `via` the uplink's default gateway, or on the device alone
for a point-to-point modem. With the defaults (5 s, 3 misses) a cut LAN moves the tunnel in about
15–20 s, then one WireGuard keepalive (`PersistentKeepalive=25` on the hub's peer) re-establishes
it. That is inside the plan's 60 s.

## Set up

1. Bring up the modem (ModemManager, `wwan0`) with a **higher route metric** than the LAN, so
   that everything else keeps preferring the LAN.
2. Bring up WireGuard with `wg-quick@wg0` (keys in `/etc/wireguard/`, never in git). Give the
   hub's peer `PersistentKeepalive = 25`.
3. `cp /opt/pikvm/config/uplink.conf.example /etc/kvm/uplink.conf`. Set `ENABLE=1` and `TARGET`
   (the endpoint's IPv4 address), and check the interface names.
4. `systemctl enable --now kvm-uplink`, then check:
   - `python3 /opt/pikvm/scripts/uplink_failover.py status`
   - `GET /hub/api/uplink` (any signed-in console user)
5. Unplug the site LAN. `journalctl -u kvm-uplink` logs the switch, and the console stays
   usable over 5G. Replug it, and the tunnel returns to the LAN without anyone restarting
   WireGuard.

The service runs as root with only `CAP_NET_ADMIN` and `CAP_NET_RAW`. `/etc/kvm/uplink.conf`
accepts only the settings in the example, and an unknown key is an error, not ignored.

## Status

`/run/kvm-uplink/status.json` holds the last round, and `GET /hub/api/uplink` serves it in the
API catalogue's shape:

```json
{"configured": true, "active": "eth", "iface": "end0", "rtt_ms": 12.3, "reachable": true,
 "wg": true, "handshake_age_s": 40, "since": "...", "switches": [{"to": "primary", "reason": "..."}]}
```

`wg` is true when the tunnel's latest handshake is under 3 minutes old **and newer than the last
failover path change**. WireGuard does not report which uplink a handshake used, so a fresh-looking
handshake from before the route moved is not evidence that the new path works. With `WG_IFACE`
configured, `reachable` requires both the active uplink probe and that path-qualified tunnel
evidence; link carrier or ICMP alone is not service health. Before the service has run, the route
answers `configured: false`, with a hint.

The saved failure/recovery counts are consecutive in-memory evidence, not durable truth. After a
`kvm-uplink` restart they start at zero, so an old status file cannot satisfy `FAIL_AFTER` or
`RECOVER_AFTER` with stale probes. The active selection is still reconciled with the actual endpoint
route before anything trusts it.

## Tested, and not

- `tests/test_uplink_failover.py` (`make test-uplink`) checks the rule with fake commands and with
  independently injected clock, probe, gateway, route and handshake evidence. The replay covers a
  transient miss, sustained loss and restoration, a dead tunnel peer, a fresh handshake that predates
  failover, a stale handshake, an external endpoint-route change, restart with a stale status file,
  and the rule that only the endpoint `/32` is written.
- As root with namespace support, the same tests build two uplinks from network namespaces (veth
  pairs to two "routers" that both answer as the endpoint). A small TCP service in each router
  identifies which path really answers. The test runs the failover loop at a one-second interval,
  cuts the LAN, times until the backup service answers, restores it, times the primary service
  independently, checks for exactly one transition per sustained change, and compares the default
  routes before and after. Skip output names the missing privilege or tool when this case cannot run.
- Not tested: a real 5G modem, a real WireGuard handshake moving to a new source address
  through carrier NAT, and the time to recover end to end. Those are the hardware half
  (`plans/USER-TODO.md`). The remaining experiment needs a separate way back before touching the
  uplink: establish the real modem and VPS peer, cut the site LAN upstream, and time both the first
  post-move handshake and the first signed-in dashboard answer; restore the LAN and time those two
  observations independently. Then, with both uplinks still answering ICMP, stop or filter the peer
  in the lab and confirm that status stays unreachable without switching or flapping before
  restoring it.
